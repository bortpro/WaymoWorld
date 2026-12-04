# Builds the easter-egg roadster in Blender and exports assets/models/roadster/roadster.glb.
# Run inside Blender (Scripting tab, or `blender -b -P scripts/blender_roadster.py`).
# It works in its own scene called "Roadster" and leaves every other scene alone.
#
# Blender axes: nose toward -Y, up +Z, origin on the ground under the car's centre. The glTF
# exporter turns that into nose +Z / up +Y, which is what js/roadster.js expects.
# Wheels are separate objects (wheel_FL/FR/RL/RR) with their origins on the axle so the game can
# spin and steer them. Everything else is joined into one mesh called "roadsterBody".

import bpy, bmesh, math, os
from mathutils import Vector, Matrix

OUT = os.environ.get('ROADSTER_OUT') or os.path.join(
    os.path.dirname(os.path.abspath(__file__)) if '__file__' in globals() else os.getcwd(),
    '..', 'assets', 'models', 'roadster', 'roadster.glb')

sc = bpy.data.scenes.get('Roadster') or bpy.data.scenes.new('Roadster')
for o in list(sc.collection.all_objects):
    bpy.data.objects.remove(o, do_unlink=True)
# Booleans, ray casts and the export all work on the window's scene: show ours while building,
# and put the previous one back at the end (set ROADSTER_KEEP_SCENE=1 to stay and look at the car)
win = bpy.context.window
prev = win.scene
win.scene = sc


def mat(name, color, rough, metal=0.0, emis=None, estr=0.0, coat=0.0):
    m = bpy.data.materials.get(name)
    if m:
        bpy.data.materials.remove(m)
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = next(n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    b.inputs['Base Color'].default_value = (*color, 1)
    b.inputs['Roughness'].default_value = rough
    b.inputs['Metallic'].default_value = metal
    if coat:
        b.inputs['Coat Weight'].default_value = coat
        b.inputs['Coat Roughness'].default_value = 0.03
    if emis:
        b.inputs['Emission Color'].default_value = (*emis, 1)
        b.inputs['Emission Strength'].default_value = estr
    return m


M = dict(
    paint=mat('rd_paint', (0.36, 0.004, 0.01), 0.34, 0.2, coat=1.0),
    glass=mat('rd_glass', (0.01, 0.012, 0.016), 0.03, 0.2),
    black=mat('rd_black', (0.012, 0.012, 0.014), 0.5, 0.1),
    interior=mat('rd_interior', (0.03, 0.03, 0.034), 0.75),
    tire=mat('rd_tire', (0.012, 0.012, 0.012), 0.9),
    rim=mat('rd_rim', (0.45, 0.47, 0.5), 0.25, 1.0),
    head=mat('rd_head', (1, 1, 1), 0.1, emis=(1, 0.97, 0.92), estr=4),
    tail=mat('rd_tail', (0.2, 0, 0), 0.2, emis=(1, 0.04, 0.06), estr=4),
    suit=mat('rd_suit', (0.9, 0.9, 0.92), 0.55),
    nozzle=mat('rd_nozzle', (0.25, 0.26, 0.28), 0.3, 1.0),
)

FW, RW, TRACK, WR = 1.42, -1.38, 0.83, 0.355   # wheel stations (s), half track, wheel radius


def link(name, me, mats):
    o = bpy.data.objects.new(name, me)
    sc.collection.objects.link(o)
    for m in mats:
        me.materials.append(m)
    return o


def obj_from_bm(name, bm, mats, smooth=True):
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    for p in me.polygons:
        p.use_smooth = smooth
    return link(name, me, mats)


def prim(name, kind, mats, loc=(0, 0, 0), rot=(0, 0, 0), scale=(1, 1, 1), smooth=True, **kw):
    bm = bmesh.new()
    if kind == 'cube':
        bmesh.ops.create_cube(bm, size=1)
    elif kind == 'cyl':
        bmesh.ops.create_cone(bm, cap_ends=True, segments=kw.get('seg', 24), radius1=kw.get('r1', 0.5),
                              radius2=kw.get('r2', kw.get('r1', 0.5)), depth=1)
    elif kind == 'sphere':
        bmesh.ops.create_uvsphere(bm, u_segments=kw.get('seg', 20), v_segments=kw.get('seg', 20) // 2, radius=0.5)
    if kw.get('bevel'):
        # bevel in real units: bake the scale first
        bmesh.ops.scale(bm, vec=scale, verts=bm.verts)
        bmesh.ops.bevel(bm, geom=bm.edges[:], offset=kw['bevel'], segments=2, affect='EDGES')
        scale = (1, 1, 1)
    o = obj_from_bm(name, bm, mats, smooth)
    o.location = loc
    o.rotation_euler = rot
    o.scale = scale
    return o


def apply_modifiers(o):
    dg = bpy.context.evaluated_depsgraph_get()
    nm = bpy.data.meshes.new_from_object(o.evaluated_get(dg))
    o.modifiers.clear()
    old = o.data
    o.data = nm
    bpy.data.meshes.remove(old)


def sharpen(me, deg=38):
    bm = bmesh.new()
    bm.from_mesh(me)
    lim = math.radians(deg)
    for e in bm.edges:
        if len(e.link_faces) == 2:
            e.smooth = e.calc_face_angle(0) < lim and e.link_faces[0].material_index == e.link_faces[1].material_index
    bm.to_mesh(me)
    bm.free()


# ---------------------------------------------------------------------------------- body
# s runs rear (-) to nose (+); blender y = -s.  (s, half width, bottom z, centre-line top z)
PROF = [
    (-2.30, 0.50, 0.52, 0.80),
    (-2.22, 0.84, 0.38, 0.88),
    (-1.95, 0.955, 0.24, 0.91),
    (-1.38, 1.00, 0.19, 0.90),
    (-0.75, 0.97, 0.18, 0.84),
    (0.00, 0.935, 0.18, 0.80),
    (0.75, 0.95, 0.18, 0.77),
    (1.42, 0.985, 0.19, 0.70),
    (1.90, 0.94, 0.21, 0.61),
    (2.18, 0.83, 0.26, 0.52),
    (2.30, 0.56, 0.33, 0.44),
]


def prof(s):
    if s <= PROF[0][0]:
        return PROF[0][1:]
    for a, b in zip(PROF, PROF[1:]):
        if s <= b[0]:
            t = (s - a[0]) / (b[0] - a[0])
            t = t * t * (3 - 2 * t) * 0.5 + t * 0.5
            return tuple(x + (y - x) * t for x, y in zip(a[1:], b[1:]))
    return PROF[-1][1:]


def fender(s):
    return 0.13 * math.exp(-((s - FW) / 0.58) ** 2) + 0.08 * math.exp(-((s - RW) / 0.62) ** 2)


def top_h(x, hw, zt, s):
    u = x / hw
    return zt + fender(s) * math.exp(-((u - 0.78) / 0.27) ** 2)


NS, NT, NSIDE, NB = 47, 12, 6, 6


def section(s):
    hw, zb, zt = prof(s)
    pts = [(hw * 0.86 * i / NB, zb) for i in range(NB)]
    side_h = top_h(hw * 0.86, hw, zt, s) - zb
    for i in range(NSIDE + 1):
        t = i / NSIDE
        if t < 0.5:
            x = hw * (0.86 + 0.14 * math.sin(t * math.pi))
            z = zb + side_h * 0.5 * (1 - math.cos(t * math.pi))
        else:
            tt = (t - 0.5) * 2
            x = hw * (1.0 - 0.14 * (1 - math.cos(tt * math.pi / 2)))
            z = zb + side_h * (0.5 + 0.5 * math.sin(tt * math.pi / 2))
        pts.append((x, z))
    for i in range(1, NT + 1):
        u = 0.86 * (1 - i / NT)
        pts.append((hw * u, top_h(hw * u, hw, zt, s)))
    return pts


bm = bmesh.new()
rings = []
for k in range(NS):
    s = -2.30 + 4.60 * k / (NS - 1)
    half = section(s)
    ring = [bm.verts.new((x, -s, z)) for x, z in half]
    ring += [bm.verts.new((-x, -s, z)) for x, z in reversed(half[1:-1])]
    rings.append(ring)
n = len(rings[0])
for a, b in zip(rings, rings[1:]):
    for i in range(n):
        bm.faces.new((a[i], a[(i + 1) % n], b[(i + 1) % n], b[i]))
bm.faces.new(rings[0])
bm.faces.new(list(reversed(rings[-1])))
body = obj_from_bm('body', bm, [M['paint'], M['black']])

# wheel wells
cutters = []
for sx in (-1, 1):
    for s in (FW, RW):
        cutters.append(prim('cut', 'cyl', [M['black']], loc=(sx * 1.0, -s, WR), rot=(0, math.pi / 2, 0),
                            scale=(0.815, 0.815, 0.68), seg=40))
for c in cutters:
    md = body.modifiers.new('b', 'BOOLEAN')
    md.operation = 'DIFFERENCE'
    md.object = c
    md.solver = 'EXACT'
    md.material_mode = 'TRANSFER'
apply_modifiers(body)
for c in cutters:
    bpy.data.objects.remove(c, do_unlink=True)
sharpen(body.data)


def surface(x, y):
    """Point and normal on the top of the body under (x, y)."""
    ok, loc, nor, _ = body.ray_cast(Vector((x, y, 3)), Vector((0, 0, -1)))
    return (loc, nor) if ok else (Vector((x, y, 0.7)), Vector((0, 0, 1)))


def on_surface(o, x, y, sink=0.0, yaw=0.0):
    loc, nor = surface(x, y)
    o.location = loc - nor * sink
    # long axis (local x) points along `yaw` in plan view, local z along the surface normal
    x = Vector((math.cos(yaw), math.sin(yaw), 0))
    x = (x - nor * x.dot(nor)).normalized()
    y = nor.cross(x)
    o.rotation_euler = Matrix((x, y, nor)).transposed().to_euler()
    return o


# -------------------------------------------------------------------------------- canopy
def belt(s):
    return prof(s)[2]


CAN = [  # s, half width at the belt, half width at the roof, roof z
    (1.02, 0.74, 0.70, None),
    (0.80, 0.78, 0.66, 0.90),
    (0.50, 0.80, 0.62, 1.03),
    (0.18, 0.80, 0.60, 1.11),
    (-0.20, 0.80, 0.60, 1.135),
    (-0.55, 0.80, 0.60, 1.12),
    (-1.00, 0.78, 0.57, 1.06),
    (-1.45, 0.73, 0.52, 0.99),
    (-1.85, 0.66, 0.46, 0.935),
    (-2.08, 0.58, 0.44, None),
]


def can_outline(hwb, hwt, b, r):
    return [(hwb, b), (hwb * 0.985, b + (r - b) * 0.25), ((hwb + hwt) / 2 + 0.03, b + (r - b) * 0.62),
            (hwt + 0.02, r - 0.06), (hwt * 0.86, r - 0.015), (hwt * 0.5, r), (0, r + 0.004)]


def can_ring(row):
    s, hwb, hwt, r = row
    b = belt(s) - 0.03
    if r is None:
        r = b + 0.035
    half = can_outline(hwb, hwt, b, r)
    return half + [(-x, z) for x, z in reversed(half[:-1])]


bm = bmesh.new()
rings = [[bm.verts.new((x, -row[0], z)) for x, z in can_ring(row)] for row in CAN]
n = len(rings[0])
ROOF = range(3, 9)   # outline segments between the two roof rails
for k, (a, b) in enumerate(zip(rings, rings[1:])):
    s_mid = (CAN[k][0] + CAN[k + 1][0]) / 2
    for i in range(n - 1):
        top = i in ROOF
        if 0.18 > s_mid > -0.55 and top:
            continue                                   # targa roof panel is off
        f = bm.faces.new((a[i], a[i + 1], b[i + 1], b[i]))
        # glass: windscreen, side windows, rear window. paint: buttresses and tail
        f.material_index = 0 if (s_mid > -0.55 or (top and s_mid > -1.45)) else 1
can = obj_from_bm('canopy', bm, [M['glass'], M['paint']])
can.modifiers.new('s', 'SUBSURF').levels = 2
apply_modifiers(can)


def hoop(name, s, thick):
    pts = can_ring(next(c for c in CAN if abs(c[0] - s) < 1e-6))
    cu = bpy.data.curves.new(name, 'CURVE')
    cu.dimensions = '3D'
    cu.bevel_depth = thick
    cu.bevel_resolution = 3
    sp = cu.splines.new('NURBS')
    sp.points.add(len(pts) - 1)
    sp.use_endpoint_u = True
    sp.order_u = 3
    for p, (x, z) in zip(sp.points, pts):
        p.co = (x, -s, z, 1)
    cu.materials.append(M['paint'])
    ob = bpy.data.objects.new(name, cu)
    sc.collection.objects.link(ob)
    return ob


hoop('hoopFront', 0.18, 0.028)
hoop('hoopRear', -0.55, 0.034)

# ------------------------------------------------------------------- interior and Starman
R = math.radians
prim('tub', 'cube', [M['interior']], loc=(0, 0.2, 0.74), scale=(1.5, 1.1, 0.5), smooth=False)
for sx in (-1, 1):
    prim('seat', 'cube', [M['interior']], loc=(sx * 0.37, 0.42, 0.88), rot=(R(-14), 0, 0), scale=(0.46, 0.14, 0.52), bevel=0.04)
    prim('headrest', 'cube', [M['interior']], loc=(sx * 0.37, 0.50, 1.10), rot=(R(-14), 0, 0), scale=(0.26, 0.1, 0.16), bevel=0.03)
prim('dash', 'cube', [M['interior']], loc=(0, -0.42, 0.9), scale=(1.4, 0.3, 0.2), bevel=0.05)
prim('steeringWheel', 'cyl', [M['black']], loc=(0.37, -0.22, 0.98), rot=(R(70), 0, 0), scale=(0.34, 0.34, 0.035), seg=20)
# The driver's left is +x. Spacesuit, helmet, left elbow on the door, right hand on the wheel.
SX = 0.37
prim('suitTorso', 'cube', [M['suit']], loc=(SX, 0.30, 0.90), rot=(R(-12), 0, 0), scale=(0.40, 0.22, 0.44), bevel=0.07)
prim('suitNeck', 'cyl', [M['black']], loc=(SX, 0.33, 1.10), scale=(0.2, 0.2, 0.06), seg=16)
prim('helmet', 'sphere', [M['suit']], loc=(SX, 0.31, 1.215), scale=(0.27, 0.29, 0.27), seg=24)
prim('visor', 'sphere', [M['glass']], loc=(SX, 0.245, 1.222), scale=(0.235, 0.2, 0.19), seg=24)
prim('armUpperL', 'cyl', [M['suit']], loc=(SX + 0.27, 0.22, 1.0), rot=(0, R(72), R(-20)), scale=(0.11, 0.11, 0.34), seg=12)
prim('armLowerL', 'cyl', [M['suit']], loc=(SX + 0.40, 0.02, 1.03), rot=(R(84), 0, R(8)), scale=(0.1, 0.1, 0.34), seg=12)
prim('gloveL', 'sphere', [M['black']], loc=(SX + 0.42, -0.17, 1.045), scale=(0.11, 0.13, 0.09), seg=12)
prim('armR', 'cyl', [M['suit']], loc=(SX - 0.14, 0.02, 0.97), rot=(R(68), 0, R(-14)), scale=(0.1, 0.1, 0.5), seg=12)


# -------------------------------------------------------------------------------- wheels
def wheel(name, x, s, width):
    bm = bmesh.new()
    p = [(0.22, -width / 2), (WR - 0.05, -width / 2), (WR - 0.012, -width / 2 + 0.03), (WR, -width / 2 + 0.07),
         (WR, width / 2 - 0.07), (WR - 0.012, width / 2 - 0.03), (WR - 0.05, width / 2), (0.22, width / 2)]
    SEG = 32
    rw = []
    for k in range(SEG):
        a = 2 * math.pi * k / SEG
        rw.append([bm.verts.new((w, r * math.cos(a), r * math.sin(a))) for r, w in p])
    for k in range(SEG):
        a, b = rw[k], rw[(k + 1) % SEG]
        for i in range(len(p) - 1):
            bm.faces.new((a[i], a[i + 1], b[i + 1], b[i]))
    tyre_faces = len(bm.faces)
    out = width / 2 - 0.035      # outer face is local +x; the right-hand wheels are turned round
    rot_y = Matrix.Rotation(math.pi / 2, 4, 'Y')
    bmesh.ops.create_cone(bm, cap_ends=True, segments=SEG, radius1=0.25, radius2=0.25, depth=width * 0.8, matrix=rot_y)
    bmesh.ops.create_cone(bm, cap_ends=True, segments=SEG, radius1=0.255, radius2=0.20, depth=0.03,
                          matrix=Matrix.Translation((out - 0.03, 0, 0)) @ rot_y)
    for k in range(5):
        for d in (-0.16, 0.16):
            a = 2 * math.pi * k / 5 + d
            bmesh.ops.create_cube(bm, size=1, matrix=Matrix.Translation((out, 0, 0)) @ Matrix.Rotation(a, 4, 'X')
                                  @ Matrix.Translation((0, 0, 0.135)) @ Matrix.Diagonal((0.03, 0.035, 0.23, 1)))
    bmesh.ops.create_cone(bm, cap_ends=True, segments=16, radius1=0.055, radius2=0.045, depth=0.05,
                          matrix=Matrix.Translation((out + 0.01, 0, 0)) @ rot_y)
    bm.faces.ensure_lookup_table()
    for i, f in enumerate(bm.faces):
        f.material_index = 0 if i < tyre_faces else 1
    o = obj_from_bm(name, bm, [M['tire'], M['rim']])
    sharpen(o.data, 30)
    o.location = (x, -s, WR)
    if x < 0:
        o.rotation_euler = (0, 0, math.pi)
    return o


wheels = [wheel('wheel_FL', TRACK, FW, 0.25), wheel('wheel_FR', -TRACK, FW, 0.25),
          wheel('wheel_RL', TRACK - 0.01, RW, 0.30), wheel('wheel_RR', -TRACK + 0.01, RW, 0.30)]

# ------------------------------------------------------------------ lights, aero, nozzles
for sx in (-1, 1):
    on_surface(prim('headlight', 'cube', [M['head']], scale=(0.36, 0.06, 0.03), bevel=0.012), sx * 0.62, -2.06, sink=0.004, yaw=sx * R(-20))
    on_surface(prim('drl', 'cube', [M['head']], scale=(0.22, 0.045, 0.03), bevel=0.012), sx * 0.84, -1.86, sink=0.004, yaw=sx * R(-62))
    prim('mirror', 'cube', [M['paint']], loc=(sx * 0.9, -0.64, 0.9), rot=(0, 0, sx * R(-8)), scale=(0.16, 0.08, 0.07), bevel=0.025)
    prim('mirrorStalk', 'cube', [M['black']], loc=(sx * 0.82, -0.64, 0.86), rot=(0, sx * R(28), 0), scale=(0.16, 0.04, 0.03))
    prim('skirt', 'cube', [M['black']], loc=(sx * 0.93, 0.0, 0.215), scale=(0.07, 1.9, 0.05), bevel=0.015)
prim('tailbar', 'cube', [M['tail']], loc=(0, 2.30, 0.745), scale=(1.02, 0.04, 0.03), bevel=0.01)
for sx in (-1, 1):
    prim('taillight', 'cube', [M['tail']], loc=(sx * 0.66, 2.262, 0.79), rot=(0, 0, sx * R(-24)), scale=(0.36, 0.04, 0.035), bevel=0.01)
prim('intake', 'cube', [M['black']], loc=(0, -2.23, 0.37), scale=(1.2, 0.06, 0.09), bevel=0.02)
prim('splitter', 'cube', [M['black']], loc=(0, -2.12, 0.225), scale=(1.66, 0.36, 0.035), bevel=0.012)
prim('diffuser', 'cube', [M['black']], loc=(0, 2.14, 0.33), scale=(1.5, 0.3, 0.2), bevel=0.03)
# Cold-gas thrusters: a row of three where the plate would be, and four lift nozzles under the floor.
# js/roadster.js puts its flames at these positions: keep them in sync.
for x in (-0.26, 0, 0.26):
    prim('rearNozzle', 'cyl', [M['nozzle']], loc=(x, 2.29, 0.56), rot=(math.pi / 2, 0, 0), scale=(0.17, 0.17, 0.14), r1=0.5, r2=0.3, seg=20)
    prim('rearNozzleCore', 'cyl', [M['black']], loc=(x, 2.345, 0.56), rot=(math.pi / 2, 0, 0), scale=(0.13, 0.13, 0.04), seg=20)
for sx in (-1, 1):
    for y in (-0.62, 0.62):
        prim('liftNozzle', 'cyl', [M['nozzle']], loc=(sx * 0.6, y, 0.15), scale=(0.22, 0.22, 0.12), r1=0.5, r2=0.34, seg=20)

# ------------------------------------------------------------------------- join and export
dg = bpy.context.evaluated_depsgraph_get()
parts = [o for o in sc.collection.all_objects if o not in wheels]
bm = bmesh.new()
slots = []
for o in parts:
    me = bpy.data.meshes.new_from_object(o.evaluated_get(dg))
    me.transform(o.matrix_world)
    remap = []
    for m in me.materials:
        if m not in slots:
            slots.append(m)
        remap.append(slots.index(m))
    start = len(bm.faces)
    bm.from_mesh(me)
    bm.faces.ensure_lookup_table()
    for f in bm.faces[start:]:
        f.material_index = remap[f.material_index] if remap else 0
    bpy.data.meshes.remove(me)
for o in parts:
    data = o.data
    bpy.data.objects.remove(o, do_unlink=True)
joined = bpy.data.meshes.new('roadsterBody')
bm.to_mesh(joined)
bm.free()
link('roadsterBody', joined, slots)

os.makedirs(os.path.dirname(OUT), exist_ok=True)
bpy.ops.export_scene.gltf(filepath=os.path.abspath(OUT), export_format='GLB', use_active_scene=True,
                          export_apply=True, export_yup=True, export_animations=False, export_cameras=False,
                          export_lights=False)
if os.environ.get('ROADSTER_KEEP_SCENE') != '1':
    win.scene = prev
tris = sum(len(p.vertices) - 2 for o in sc.collection.all_objects for p in o.data.polygons)
print('exported', os.path.abspath(OUT), os.path.getsize(OUT), 'bytes,', tris, 'tris')
