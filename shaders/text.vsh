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
//   - Text opacity about 70%: marks the display as a portal view.
//   - Position: the block it is in is the portal's anchor: the lowest, leftmost
//     block of the opening (lowest x or z). Inside that block,
//       x = 0.2 + 0.01 * (w - 1)                 opening width
//       z = 0.2 + 0.01 * (h - 1) + 0.3 * axisX   opening height; axisX = 1 when
//                                                 the portal faces along x
//       y = 0.05
//   - Layout: yaw 0, scale 0.002, left aligned, first line a 20 px space glyph
//     (U+E000), then one 5 px glyph per line. Every glyph corner then has a known
//     offset from the display position, which tells which corner it is.
//   - Glyph colour, per face:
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
vec2 portalUv;

const vec4 HIDDEN = vec4(2.0, 2.0, 2.0, 1.0);
const float GLYPH_UNIT = 0.025 * 0.002;   // one font pixel at scale 0.002, in blocks
const float MAX_DISTANCE = 96.0;          // corners are too imprecise past this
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

void main() {
    gl_Position = ProjMat * ModelViewMat * vec4(Position, 1.0);
    vec4 color = Color;
    portalPos = vec3(0.0);
    portalRect = vec4(0.0);
    portalInfo = vec3(0.0);
    portalRowZ = vec4(0.0);
    portalRowW = vec4(0.0);
    portalUv = UV0;
    bool marked = Color.a > 0.45 && Color.a < 0.85;
    vec3 fogPos = Position;

#if !defined(IS_GUI) && !defined(IS_SEE_THROUGH)
    if (marked) {
        // Relative to CameraBlockPos, so the numbers stay small and exact.
        vec3 rel = Position - CameraOffset;
        vec3 anchor = floor(rel);
        vec3 fr = rel - anchor;
        int w = int(round((fr.x - 0.2) / 0.01)) + 1;
        float zCode = (fr.z - 0.2) / 0.01;
        float axisX = zCode > 29.5 ? 1.0 : 0.0;
        int h = int(round(zCode - 30.0 * axisX)) + 1;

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
        } else if (face == 6) {
            local = CROSS_O[shape] + cx * CROSS_R[shape] + cy * vec3(0, -1, 0);
        } else {
            // Backdrop: a plane through the cell, facing back to the opening.
            kind = 2.0;
            vec3 n = axisX > 0.5 ? vec3(1, 0, 0) : vec3(0, 0, 1);
            float planeN = dot(base, n) + 0.5;
            float cellN = dot(base + cell, n);
            vec3 outward = cellN > planeN ? -n : n;
            vec3 right = cross(vec3(0, 1, 0), outward);
            local = 400.0 * ((2.0 * cx - 1.0) * right + (1.0 - 2.0 * cy) * vec3(0, 1, 0));
        }
        vec3 pos = base + cell + local;

        float lateral = axisX > 0.5 ? base.z : base.x;
        portalPos = pos;
        portalRect = vec4(lateral, lateral + float(w), base.y, base.y + float(h));
        portalInfo = vec3(kind, axisX, (axisX > 0.5 ? base.x : base.z) + 0.5);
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
