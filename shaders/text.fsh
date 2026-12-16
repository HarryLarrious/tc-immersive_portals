#version 330
#extension GL_ARB_separate_shader_objects : require

// Vanilla 26.3 core/text.fsh, plus portal faces (see text.vsh).
//
// A portal face is drawn only where the line from the camera to it passes
// through its opening, and through the outer (real) opening the player looks
// through: the same one, except for a portal seen inside another portal's view.
// Its depth is pulled forward to just behind the outer opening (less than half
// a block), keeping the order of faces among themselves, so it draws over the
// real world behind the portal and under anything in front.

#if !defined(IS_GUI) && !defined(IS_SEE_THROUGH)
#include <minecraft:fog.glsl>
#endif

#include <minecraft:dynamictransforms.glsl>
#include <minecraft:oit.glsl>

uniform sampler2D Sampler0;

#if !defined(IS_GUI) && !defined(IS_SEE_THROUGH)
layout(location = 0) in float sphericalVertexDistance;
layout(location = 1) in float cylindricalVertexDistance;
#endif

layout(location = 2) in vec4 vertexColor;
layout(location = 3) in vec2 texCoord0;
layout(location = 4) in vec3 portalPos;
layout(location = 5) flat in vec4 portalRect;
layout(location = 6) flat in vec3 portalInfo;
layout(location = 7) flat in vec4 portalRowZ;
layout(location = 8) flat in vec4 portalRowW;
layout(location = 9) flat in vec4 outerRect;
layout(location = 10) flat in vec2 outerInfo;

#ifndef OIT_ALPHA_ONLY
layout(location = 0) out vec4 fragColor;
#endif

vec4 calculateFinalColor(vec4 color) {
    #ifdef OIT_ACCUMULATE
    color = sampleColorForAccumulation(color);
    #endif

    #if !defined(IS_SEE_THROUGH) && !defined(IS_GUI)

    #ifdef OIT_ACCUMULATE
    vec4 fogColor = vec4(FogColor.rgb * color.a, FogColor.a);
    #else
    vec4 fogColor = FogColor;
    #endif

    color = apply_fog(color, sphericalVertexDistance, cylindricalVertexDistance, FogEnvironmentalStart, FogEnvironmentalEnd, FogRenderDistanceStart, FogRenderDistanceEnd, fogColor);
    #endif

    return color;
}

void main() {
    #ifdef IS_GRAYSCALE
    vec4 texColor = texture(Sampler0, texCoord0).rrrr;
    #else
    vec4 texColor = texture(Sampler0, texCoord0);
    #endif

    vec4 color = texColor * vertexColor * ColorModulator;
    float depth = gl_FragCoord.z;
    bool portal = false;

#if !defined(IS_GUI) && !defined(IS_SEE_THROUGH)
    if (portalInfo.x > 0.5) {
        portal = true;
        vec3 p = portalPos;
        bool axisX = portalInfo.y > 0.5;
        float plane = portalInfo.z;
        float pn = axisX ? p.x : p.z;
        // The opening must lie between the camera (the origin) and the face.
        if (pn * plane <= 0.0 || abs(pn) < abs(plane)) {
            discard;
        }
        float t = plane / pn;
        vec3 hit = p * t;
        float side = axisX ? hit.z : hit.x;
        if (side < portalRect.x || side > portalRect.y || hit.y < portalRect.z || hit.y > portalRect.w) {
            discard;
        }
        // The outer opening: the real one, in front of this one.
        bool outerX = outerInfo.x > 0.5;
        float outerPlane = outerInfo.y;
        float on = outerX ? p.x : p.z;
        if (on * outerPlane <= 0.0 || abs(on) < abs(outerPlane)) {
            discard;
        }
        float outerT = outerPlane / on;
        vec3 outerHit = p * outerT;
        float outerSide = outerX ? outerHit.z : outerHit.x;
        if (outerSide < outerRect.x || outerSide > outerRect.y || outerHit.y < outerRect.z || outerHit.y > outerRect.w) {
            discard;
        }
        vec3 dir = normalize(p);
        if (portalInfo.x > 1.5) {
            // Backdrop: sky above the horizon, the fog colour below it.
            vec3 horizon = FogColor.rgb;
            vec3 high = horizon * vec3(0.80, 0.885, 1.0);
            vec3 sky = mix(horizon, high, smoothstep(0.0, 0.5, dir.y));
            color = vec4(sky, 1.0);
        } else {
            if (texColor.a < 0.1) {
                discard;
            }
            color = vec4(texColor.rgb * vertexColor.rgb, 1.0);
            color = calculateFinalColor(color);
        }
        float beyond = length(p) * (1.0 - outerT);
        vec3 shown = outerHit + dir * (0.45 * (1.0 - exp(-beyond / 20.0)));
        float z = dot(portalRowZ, vec4(shown, 1.0)) / dot(portalRowW, vec4(shown, 1.0));
        #ifdef RENDERPEARL_DEPTH_IS_ZERO_TO_ONE
        depth = z;
        #else
        depth = z * 0.5 + 0.5;
        #endif
    }
    gl_FragDepth = depth;
#endif

    if (!portal && color.a < 0.1) {
        discard;
    }

    #ifdef OIT_ALPHA_ONLY
    executeAlphaOnlyPhase(depth, color.a);
    #else
    fragColor = portal ? color : calculateFinalColor(color);
    #endif
}
