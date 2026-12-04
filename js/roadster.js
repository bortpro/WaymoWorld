// Easter egg: a flying roadster with a spacesuit at the wheel (type "starman" or "dontpanic" while
// playing, see main.js). The model is built in Blender by scripts/blender_roadster.py.
//
// Z fires the two lift thrusters on the left side, X the two on the right. Both together push the
// car straight up along its own roof; one alone also rolls it, so holding one in the air is a barrel
// roll. A gyro levels the car to the nearest upright when the thrusters are balanced.
//
// It is local only: the server protocol carries x, z, heading and speed, so other players still see
// a taxi on the street below.

import { G, getElevation, getTerrainNormal, normalizeAngle, clamp } from './shared.js';
import { contactShadowMaterial } from './car.js';
import { radialCanvas } from './materials.js';
import { sound } from './sound.js';

const V = (x, y, z) => new BABYLON.Vector3(x, y, z);

const GRAVITY = 22;
const THRUST = 26;        // per side, along the car's up axis: one side alone just beats gravity
const ROLL_ACCEL = 14;    // rad/s^2 from one side firing alone
const CEILING = 650;      // thrust fades out over the last 80 below this
const HARD_LANDING = 34;

// Nozzle positions on the model: x is the driver's left, y up, z forward (see blender_roadster.py)
const LIFT_NOZZLES = [[0.6, 0.09, 0.62], [0.6, 0.09, -0.62], [-0.6, 0.09, 0.62], [-0.6, 0.09, -0.62]];
const REAR_NOZZLES = [[-0.26, 0.56, -2.36], [0, 0.56, -2.36], [0.26, 0.56, -2.36]];

export function newFlightState() {
    return { vy: 0, roll: 0, rollVel: 0, pitch: 0, dvx: 0, dvz: 0, airborne: false, left: 0, right: 0, rear: 0 };
}

// --- model ---------------------------------------------------------------------------------------

let loading = null;
export function loadRoadster() {
    if (!loading) {
        loading = BABYLON.SceneLoader.ImportMeshAsync(null, 'assets/models/roadster/', 'roadster.glb', G.scene)
            .then(build)
            .catch(err => { loading = null; throw err; });
    }
    return loading;
}

function build(result) {
    const scene = G.scene;
    const root = new BABYLON.TransformNode('roadster', scene);
    const glb = result.meshes[0];          // the loader's __root__ (identity: the scene is right-handed)
    glb.parent = root;

    // Wheels: steer node on the axle -> spin node -> the wheel as exported
    const wheels = [];
    for (const [name, front] of [['wheel_FL', true], ['wheel_FR', true], ['wheel_RL', false], ['wheel_RR', false]]) {
        const node = glb.getDescendants(false).find(n => n.name === name);
        if (!node) throw new Error('roadster.glb is missing ' + name);
        const steer = new BABYLON.TransformNode('steer', scene);
        steer.parent = root;
        steer.position.copyFrom(node.position);
        const spin = new BABYLON.TransformNode('spin', scene);
        spin.parent = steer;
        node.parent = spin;
        node.position.setAll(0);
        wheels.push({ steer, spin, front, side: 1 });
    }

    const meshes = root.getChildMeshes(false);
    for (const m of meshes) {
        m.isPickable = false;
        m.receiveShadows = true;
        G.shadows?.addShadowCaster(m);
        G.glow?.addIncludedOnlyMesh(m);     // head and tail lights
    }

    // Thruster plumes: additive cones hanging off each nozzle, stretched by the thrust level
    const plumeMat = new BABYLON.StandardMaterial('plumeMat', scene);
    plumeMat.emissiveColor = new BABYLON.Color3(0.5, 0.85, 1.0);
    plumeMat.disableLighting = true;
    plumeMat.alpha = 0.8;
    plumeMat.alphaMode = BABYLON.Engine.ALPHA_ADD;
    plumeMat.disableDepthWrite = true;
    plumeMat.backFaceCulling = false;
    const plume = (pos, width, rear) => {
        const m = BABYLON.MeshBuilder.CreateCylinder('plume', { diameterTop: width, diameterBottom: 0, height: 1, tessellation: 12, cap: BABYLON.Mesh.NO_CAP }, scene);
        m.bakeTransformIntoVertices(BABYLON.Matrix.Translation(0, -0.5, 0));   // wide end at the nozzle
        m.material = plumeMat;
        m.parent = root;
        m.position.set(...pos);
        if (rear) m.rotation.x = Math.PI / 2;     // -y (the plume) swings round to -z
        m.isPickable = false;
        m.setEnabled(false);
        G.glow?.addIncludedOnlyMesh(m);
        return m;
    };
    const lift = LIFT_NOZZLES.map(p => ({ mesh: plume(p, 0.2, false), left: p[0] > 0 }));
    const rear = REAR_NOZZLES.map(p => plume(p, 0.15, true));

    // Exhaust sparks, one system per side
    const tex = new BABYLON.DynamicTexture('thrustTex', radialCanvas(64, [[0, 'rgba(255,255,255,1)'], [0.3, 'rgba(255,255,255,0.7)'], [1, 'rgba(255,255,255,0)']]), scene, true);
    tex.hasAlpha = true;
    tex.update(true);
    const exhaust = (name) => {
        const ps = new BABYLON.ParticleSystem(name, G.quality === 'low' ? 80 : 220, scene);
        ps.particleTexture = tex;
        ps.emitter = V(0, -1000, 0);
        ps.minEmitBox = V(-0.12, 0, -0.12);
        ps.maxEmitBox = V(0.12, 0, 0.12);
        ps.color1 = new BABYLON.Color4(0.8, 1.0, 1.0, 1);
        ps.color2 = new BABYLON.Color4(0.35, 0.75, 1.0, 1);
        ps.colorDead = new BABYLON.Color4(0.1, 0.2, 0.5, 0);
        ps.minSize = 0.18; ps.maxSize = 0.55;
        ps.minLifeTime = 0.2; ps.maxLifeTime = 0.5;
        ps.minEmitPower = 0.8; ps.maxEmitPower = 1.2;
        ps.gravity = V(0, -6, 0);
        ps.blendMode = BABYLON.ParticleSystem.BLENDMODE_ADD;
        ps.emitRate = 0;
        ps.start();
        return ps;
    };

    // Shadow on whatever is below. Not parented: it stays on the ground while the car flies
    const blob = BABYLON.MeshBuilder.CreateGround('roadsterShadow', { width: 2.5, height: 5.2 }, scene);
    blob.material = contactShadowMaterial(scene);
    blob.isPickable = false;
    blob.rotationQuaternion = BABYLON.Quaternion.Identity();

    root.setEnabled(false);
    blob.setEnabled(false);
    return { root, wheels, turret: null, meshes, lift, rear, blob, exhaust: { left: exhaust('thrustL'), right: exhaust('thrustR') }, tick: 0 };
}

// --- flight --------------------------------------------------------------------------------------

// The car's axes in the air: heading, then pitch (nose up), then roll (positive lifts the left side)
export function flightAxes(v) {
    const f = v.fly, sa = Math.sin(v.angle), ca = Math.cos(v.angle);
    const cp = Math.cos(f.pitch), sp = Math.sin(f.pitch), cr = Math.cos(f.roll), sr = Math.sin(f.roll);
    const fwd = V(sa * cp, sp, ca * cp);
    const up1 = V(-sa * sp, cp, -ca * sp);
    const left = V(ca * cr + up1.x * sr, up1.y * sr, -sa * cr + up1.z * sr);
    const up = V(up1.x * cr - ca * sr, up1.y * cr, up1.z * cr + sa * sr);
    return { left, up, fwd };
}

// What the car would rest on at (x, z): the street, or a roof it is above
export function floorAt(x, z, y) {
    let h = getElevation(x, z);
    for (const b of G.buildings) {
        if (y > b.maxY - 2 && b.maxY > h && x > b.minX - 1 && x < b.maxX + 1 && z > b.minZ - 1 && z < b.maxZ + 1) h = b.maxY;
    }
    return h;
}

// Runs after the car has moved in x and z this frame
export function stepFlight(v, dt) {
    const f = v.fly, k = G.keys;
    const ease = Math.min(1, 14 * dt);
    f.left += ((k.z ? 1 : 0) - f.left) * ease;
    f.right += ((k.x ? 1 : 0) - f.right) * ease;

    const floor = floorAt(v.pos.x, v.pos.z, v.pos.y);
    const up = f.airborne ? flightAxes(v).up : V(0, 1, 0);
    const thrust = THRUST * (f.left + f.right) * clamp((CEILING - v.pos.y) / 80, 0, 1);

    if (!f.airborne) {
        // lift off under thrust, or drive off the edge of a roof
        if (thrust > GRAVITY + 1 || v.pos.y - floor > 2.5) {
            f.airborne = true;
            f.vy = Math.max(f.vy, 0);
        } else {
            v.pos.y = floor;
            f.vy = f.roll = f.rollVel = 0;
            f.dvx *= Math.pow(0.001, dt);
            f.dvz *= Math.pow(0.001, dt);
            f.pitch *= Math.pow(0.001, dt);
            return;
        }
    }

    f.vy += (thrust * up.y - GRAVITY) * dt;
    f.vy *= Math.pow(0.6, dt);
    f.dvx = (f.dvx + thrust * up.x * dt) * Math.pow(0.25, dt);   // a rolled car slides sideways under thrust
    f.dvz = (f.dvz + thrust * up.z * dt) * Math.pow(0.25, dt);

    // no roll torque until the wheels are clear of the ground, or the car would roll through it
    const clearance = clamp((v.pos.y - floor - 0.3) / 1.5, 0, 1);
    const diff = f.left - f.right;
    f.rollVel += diff * ROLL_ACCEL * clearance * dt;
    if (Math.abs(diff) < 0.2) {
        // gyro: a damped spring to the nearest upright, so a roll you let go of past halfway completes
        f.rollVel += (-normalizeAngle(f.roll) * 14 - f.rollVel * 5) * dt;
    } else {
        f.rollVel *= Math.pow(0.25, dt);
    }
    f.roll += f.rollVel * dt;

    const pitchTarget = clamp(Math.atan2(f.vy, 45 + Math.abs(v.speed)) * 0.9, -0.5, 0.55);
    f.pitch += (pitchTarget - f.pitch) * Math.min(1, 5 * dt);

    v.pos.y += f.vy * dt;
    if (v.pos.y <= floor && f.vy <= 0) {
        const impact = -f.vy;
        v.pos.y = floor;
        if (Math.cos(f.roll) > 0.7 && impact < HARD_LANDING) {
            f.airborne = false;
            f.vy = f.roll = f.rollVel = 0;
            if (impact > 12) { G.camKick = impact / 60; sound.playHit(); }
        } else {
            // on its roof, or far too fast: bounce and let the gyro sort it out
            f.vy = Math.max(9, impact * 0.45);
            f.rollVel += (Math.random() - 0.5) * 3;
            v.speed *= 0.7;
            G.camKick = 0.7;
            sound.playHit();
        }
    }
}

// --- per-frame visuals ---------------------------------------------------------------------------

const scratch = BABYLON.Matrix.Identity();
export function updateRoadsterFx(v, dt) {
    const c = v.car, f = v.fly, shown = v.root.isEnabled();
    const throttle = clamp((G.keys.w ? 1 : 0) + G.joy.throttle, 0, 1);
    const rearTarget = !shown ? 0 : v.boosting ? 1.5 : f.airborne ? throttle : 0;
    f.rear += (rearTarget - f.rear) * Math.min(1, 10 * dt);

    for (const p of c.lift) {
        const level = shown ? (p.left ? f.left : f.right) : 0;
        p.mesh.setEnabled(level > 0.03);
        p.mesh.scaling.y = level * (1.5 + Math.random() * 0.7);
    }
    for (const m of c.rear) {
        m.setEnabled(f.rear > 0.03);
        m.scaling.y = f.rear * (1.1 + Math.random() * 0.5);
    }

    // exhaust: alternate between the front and rear nozzle of each side
    const ax = f.airborne ? flightAxes(v) : { left: V(Math.cos(v.angle), 0, -Math.sin(v.angle)), up: V(0, 1, 0), fwd: V(Math.sin(v.angle), 0, Math.cos(v.angle)) };
    c.tick++;
    const fore = c.tick % 2 ? 0.62 : -0.62;
    for (const [ps, side, level] of [[c.exhaust.left, 0.6, f.left], [c.exhaust.right, -0.6, f.right]]) {
        ps.emitRate = shown ? level * (G.quality === 'low' ? 50 : 140) : 0;
        ps.emitter.copyFrom(v.pos).addInPlace(ax.left.scale(side)).addInPlace(ax.fwd.scale(fore)).addInPlace(ax.up.scale(0.05));
        const down = ax.up.scale(-16);
        ps.direction1.copyFrom(down).addInPlaceFromFloats(-2.5, -2.5, -2.5);
        ps.direction2.copyFrom(down).addInPlaceFromFloats(2.5, 2.5, 2.5);
    }

    // shadow on the ground or roof below, fading with height
    const floor = floorAt(v.pos.x, v.pos.z, v.pos.y);
    const onStreet = floor <= getElevation(v.pos.x, v.pos.z) + 0.01;
    const normal = onStreet ? getTerrainNormal(v.pos.x, v.pos.z) : V(0, 1, 0);
    const heading = V(Math.sin(v.angle), 0, Math.cos(v.angle));
    const fwd = heading.subtract(normal.scale(BABYLON.Vector3.Dot(heading, normal))).normalize();
    BABYLON.Matrix.FromXYZAxesToRef(BABYLON.Vector3.Cross(normal, fwd), normal, fwd, scratch);
    BABYLON.Quaternion.FromRotationMatrixToRef(scratch, c.blob.rotationQuaternion);
    c.blob.position.set(v.pos.x, floor, v.pos.z).addInPlace(normal.scale(0.04));
    const height = v.pos.y - floor;
    c.blob.setEnabled(shown);
    c.blob.visibility = clamp(1 - height / 60, 0.12, 1);
    c.blob.scaling.setAll(1 + clamp(height / 40, 0, 1.2));

    sound.setThrust(shown ? (f.left + f.right) * 0.5 + f.rear * 0.25 : 0);
}

// Park the effects when the car is swapped back out
export function stowRoadster(car) {
    car.blob.setEnabled(false);
    car.exhaust.left.emitRate = car.exhaust.right.emitRate = 0;
    for (const p of car.lift) p.mesh.setEnabled(false);
    for (const m of car.rear) m.setEnabled(false);
    sound.setThrust(0);
}
