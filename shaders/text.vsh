#version 330
#extension GL_ARB_separate_shader_objects : require

// Vanilla 26.3 core/text.vsh, plus portal faces.
//
// A portal view is a set of text displays. Each glyph in them is one block face
// of the world behind the other portal. This shader moves the glyph from where
// the text display draws it to where the face belongs behind this portal, and
// text.fsh clips it to the opening. Other text renders exactly as vanilla.
//
// How a display carries its data (the server side is tc/views.tc):
//   - Layout: yaw 0, scale 0.001, left aligned, first line a 20 px space glyph
//     (U+E000), then one glyph per line, at most 300 lines. The text then stays
//     within 0.0005 of the display in x and z and 0.08 above it in y.
//   - Position: the block it is in is the anchor: the lowest block of the opening
//     with the lowest x or z. Inside that block,
//       x = 0.001 + 0.002 * X    X = (w - 1) + 31 * xa
//       y = 0.01 + 0.1 * Y       Y = 0..7
//       z = 0.001 * (Z + 1)      Z = (h - 1) + 31 * axisX + 62 * za
//     w, h: opening size; axisX = 1 when the portal faces along x.
//   - Text opacity: 48% for a view seen straight through its own portal. 50% + O
//     for a nested view: a portal seen inside another portal's view.
//   - Nested views only: V = xa + 16 * za + 256 * Y + 2048 * O holds
//       bits 0-1   r: quarter turns (x, z) -> (-z, x) from the view's own place
//       bit 2      outer portal faces along x
//       bits 3-5   outer opening's side start - the anchor's, + 4
//       bits 6-8   outer opening's bottom - the anchor's, + 4
//       bits 9-11  outer width - w, + 4
//       bits 12-14 outer height - h, + 4
//     and the brightness (block * 16 + sky) holds the outer portal's plane - the
//     anchor's (centre of the block), + 128, along the outer portal's facing.
//     The outer portal is the real one the player looks through; the faces are
//     the view of the portal whose opening this display marks, turned by r.
//   - Glyph colour, per face, from the view's own anchor:
//       red   = dx + 32 | shape bit 0 << 6 | tint << 7
//       green = dz + 32 | shape bit 1 << 6 | face bit 0 << 7
//       blue  = dy + 32 | face bits 1-2 << 6
//     (dx, dy, dz): the face's block, from the anchor, each -32..31.
//     face: 0 down, 1 up, 2 north, 3 south, 4 west, 5 east, 6 cross plant,
//           7 backdrop (a far plane behind everything, drawn as sky).
//     shape: 0 full, 1 lower half, 2 upper half, 3 low (1/16), or with tint:
//            water. For a cross plant: which diagonal and side.

#if !defined(IS_GUI) && !defined(IS_SEE_THROUGH)
#include <minecraft:fog.glsl>
#include <minecraft:sample_lightmap.glsl>
#endif

#include <minecraft:globals.glsl>
#include <minecraft:dynamictransforms.glsl>
#include <minecraft:projection.glsl>

layout(location = 0) in vec3 Position;
layout(location = 1) in vec4 Color;
layout(location = 2) in vec2 UV0;
#if !defined(IS_GUI) && !defined(IS_SEE_THROUGH)
layout(location = 3) in ivec2 UV2;
#endif

#if !defined(IS_GUI) && !defined(IS_SEE_THROUGH)
uniform sampler2D Sampler2;
layout(location = 0) out float sphericalVertexDistance;
layout(location = 1) out float cylindricalVertexDistance;
#endif

layout(location = 2) out vec4 vertexColor;
layout(location = 3) out vec2 texCoord0;
// Portal faces only (portalInfo.x > 0), all camera-relative:
layout(location = 4) out vec3 portalPos;         // where the face really is
layout(location = 5) flat out vec4 portalRect;   // opening: side min, side max, y min, y max
layout(location = 6) flat out vec3 portalInfo;   // kind (0 text, 1 face, 2 backdrop), axisX, plane
layout(location = 7) flat out vec4 portalRowZ;   // rows 3 and 4 of ProjMat * ModelViewMat,
layout(location = 8) flat out vec4 portalRowW;   // for the depth text.fsh writes
layout(location = 9) flat out vec4 outerRect;    // the outer opening, as portalRect
layout(location = 10) flat out vec2 outerInfo;   // outer axisX, outer plane
vec2 portalUv;

const vec4 HIDDEN = vec4(2.0, 2.0, 2.0, 1.0);
const float MAX_DISTANCE = 96.0;          // positions are too imprecise past this
const vec3 GREEN = vec3(0.52, 0.71, 0.27);
const vec3 WATER = vec3(0.25, 0.46, 0.89);

// Faces 0-5: top-left corner, right and down, as seen from outside the block.
const vec3 FACE_O[6] = vec3[6](vec3(0, 0, 1), vec3(0, 1, 0), vec3(1, 1, 0), vec3(0, 1, 1), vec3(0, 1, 0), vec3(1, 1, 1));
const vec3 FACE_R[6] = vec3[6](vec3(1, 0, 0), vec3(1, 0, 0), vec3(-1, 0, 0), vec3(1, 0, 0), vec3(0, 0, 1), vec3(0, 0, -1));
const vec3 FACE_D[6] = vec3[6](vec3(0, 0, -1), vec3(0, 0, 1), vec3(0, -1, 0), vec3(0, -1, 0), vec3(0, -1, 0), vec3(0, -1, 0));
const float FACE_SHADE[6] = float[6](0.5, 1.0, 0.8, 0.8, 0.6, 0.6);
// Cross plants: diagonal A front and back, diagonal B front and back.
const vec3 CROSS_O[4] = vec3[4](vec3(0.15, 1, 0.15), vec3(0.85, 1, 0.85), vec3(0.15, 1, 0.85), vec3(0.85, 1, 0.15));
const vec3 CROSS_R[4] = vec3[4](vec3(0.7, 0, 0.7), vec3(-0.7, 0, -0.7), vec3(0.7, 0, -0.7), vec3(-0.7, 0, 0.7));

// r quarter turns about y: (x, z) -> (-z, x) each.
vec3 turn(vec3 v, int r) {
    if (r == 1) return vec3(-v.z, v.y, v.x);
    if (r == 2) return vec3(-v.x, v.y, -v.z);
    if (r == 3) return vec3(v.z, v.y, -v.x);
    return v;
}

void main() {
    gl_Position = ProjMat * ModelViewMat * vec4(Position, 1.0);
    vec4 color = Color;
    portalPos = vec3(0.0);
    portalRect = vec4(0.0);
    portalInfo = vec3(0.0);
    portalRowZ = vec4(0.0);
    portalRowW = vec4(0.0);
    outerRect = vec4(0.0);
    outerInfo = vec2(0.0);
    portalUv = UV0;
    bool marked = Color.a > 0.45 && Color.a < 0.85;
    vec3 fogPos = Position;

#if !defined(IS_GUI) && !defined(IS_SEE_THROUGH)
    if (marked) {
        // Relative to CameraBlockPos, so the numbers stay small and exact.
        vec3 rel = Position - CameraOffset;
        vec3 anchor = floor(rel);
        vec3 fr = rel - anchor;
        int X = int(round((fr.x - 0.001) / 0.002));
        int Y = int(floor(fr.y * 10.0));
        int Z = int(round(fr.z * 1000.0)) - 1;
        int w = X % 31 + 1;
        int h = Z % 31 + 1;
        bool axisX = (Z / 31) % 2 == 1;
        int opacity = int(round(Color.a * 100.0));
        bool nested = opacity >= 50;
        int r = 0;
        int V = 0;
        if (nested) {
            V = X / 31 + 16 * (Z / 62) + 256 * Y + 2048 * (opacity - 50);
            r = V & 3;
        }
        bool baseAxisX = axisX != ((r & 1) == 1);

        // Corner of the glyph, from its atlas coordinates: the font atlas is 256
        // pixels wide and every glyph's UV is nudged 0.01 pixel inwards, so the
        // left and top edges sit just past a whole pixel and the right and bottom
        // just before one.
        vec2 uvPixel = fract(UV0 * 256.0);
        float cx = uvPixel.x > 0.5 ? 1.0 : 0.0;
        float cy = uvPixel.y > 0.5 ? 1.0 : 0.0;
        // Text runs along +x and down -y on every client tested, so the atlas corner
        // is the corner in the world too.
        vec2 uv = UV0;
        portalUv = uv;

        ivec3 c = ivec3(round(Color.rgb * 255.0));
        vec3 cell = vec3((c.r & 63) - 32, (c.b & 63) - 32, (c.g & 63) - 32);
        int shape = ((c.r >> 6) & 1) | (((c.g >> 6) & 1) << 1);
        bool tint = (c.r >> 7) == 1;
        int face = (c.g >> 7) | ((c.b >> 6) << 1);

        vec3 base = anchor + CameraOffset;   // anchor block, camera-relative
        // Everything below is first worked out in the view's own place (its
        // anchor at the origin), then turned into this opening.
        vec3 local;
        float shade = 1.0;
        float kind = 1.0;
        if (face < 6) {
            local = FACE_O[face] + cx * FACE_R[face] + cy * FACE_D[face];
            float y0 = 0.0;
            float y1 = 1.0;
            if (tint && shape == 3) {
                y1 = 0.875;   // water
            } else if (shape == 1) {
                y1 = 0.5;
            } else if (shape == 2) {
                y0 = 0.5;
            } else if (shape == 3) {
                y1 = 0.0625;
            }
            local.y = mix(y0, y1, local.y);
            shade = FACE_SHADE[face];
            if (face >= 2 && (r & 1) == 1) {
                shade = face < 4 ? 0.6 : 0.8;
            }
        } else if (face == 6) {
            local = CROSS_O[shape] + cx * CROSS_R[shape] + cy * vec3(0, -1, 0);
        } else {
            // Backdrop: a plane through the cell, facing back to the opening.
            kind = 2.0;
            vec3 n = baseAxisX ? vec3(1, 0, 0) : vec3(0, 0, 1);
            vec3 outward = dot(cell, n) > 0.5 ? -n : n;
            vec3 right = cross(vec3(0, 1, 0), outward);
            local = 400.0 * ((2.0 * cx - 1.0) * right + (1.0 - 2.0 * cy) * vec3(0, 1, 0));
        }
        // The view's anchor block lands on whichever end of this opening its
        // first block turned to.
        vec3 along = turn(baseAxisX ? vec3(0, 0, 1) : vec3(1, 0, 0), r);
        vec3 start = base + (along.x + along.z < 0.0 ? float(w - 1) * -along : vec3(0.0));
        vec3 mid = vec3(0.5, 0.0, 0.5);
        vec3 pos = start + mid + turn(cell + local - mid, r);

        float lateral = axisX ? base.z : base.x;
        float plane = (axisX ? base.x : base.z) + 0.5;
        portalPos = pos;
        portalRect = vec4(lateral, lateral + float(w), base.y, base.y + float(h));
        portalInfo = vec3(kind, axisX ? 1.0 : 0.0, plane);
        outerRect = portalRect;
        outerInfo = vec2(portalInfo.y, plane);
        if (nested) {
            bool outerX = ((V >> 2) & 1) == 1;
            float side = (outerX ? base.z : base.x) + float(((V >> 3) & 7) - 4);
            float bottom = base.y + float(((V >> 6) & 7) - 4);
            float ow = float(w + ((V >> 9) & 7) - 4);
            float oh = float(h + ((V >> 12) & 7) - 4);
            int light = (UV2.x >> 4) * 16 + (UV2.y >> 4) - 128;
            outerRect = vec4(side, side + ow, bottom, bottom + oh);
            outerInfo = vec2(outerX ? 1.0 : 0.0, (outerX ? base.x : base.z) + 0.5 + float(light));
        }
        mat4 m = ProjMat * ModelViewMat;
        portalRowZ = vec4(m[0][2], m[1][2], m[2][2], m[3][2]);
        portalRowW = vec4(m[0][3], m[1][3], m[2][3], m[3][3]);

        if (length(Position) > MAX_DISTANCE) {
            gl_Position = HIDDEN;
        } else {
            gl_Position = m * vec4(pos, 1.0);
        }
        // Day and night follow the sky light; the face keeps its block shading.
        vec3 light = sample_lightmap(Sampler2, ivec2(0, 240)).rgb;
        vec3 tintColor = !tint ? vec3(1.0) : (shape == 3 && face < 6 ? WATER : GREEN);
        color = vec4(tintColor * shade * light, 1.0);
        fogPos = pos;
    }
#else
    if (marked) {
        gl_Position = HIDDEN;
    }
#endif

#if !defined(IS_GUI) && !defined(IS_SEE_THROUGH)
    sphericalVertexDistance = fog_spherical_distance(fogPos);
    cylindricalVertexDistance = fog_cylindrical_distance(fogPos);
    vertexColor = marked ? color : Color * sample_lightmap(Sampler2, UV2);
#else
    vertexColor = Color;
#endif
    texCoord0 = marked ? portalUv : UV0;
}
