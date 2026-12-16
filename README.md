# tc-immersive_portals

See-through portals for DiamondFire, written in Terracotta (1.0.0-beta.10). You
see the other side in 3D through the opening and walk through without a loading
screen. The view is drawn by the GPU: the server sends the blocks once as text
displays, and a core shader in the resource pack draws them behind the portal.
Nothing real is changed.

## Use

In play mode, as a plot developer or builder:

```
@portal new a          builds a 3 x 3 portal in front of you
@portal new b          somewhere else
@portal link a b       the view appears in about 20 seconds
```

| Command | What it does |
| --- | --- |
| `@portal new <name> [width] [height] [block]` | Builds a framed portal. Replaces blocks there |
| `@portal create <name>` | Uses the frame you stand in. Look through it |
| `@portal link <a> <b>` | Joins two portals of the same size |
| `@portal flip <name>` | Makes it lead out of its other side |
| `@portal unlink <name>`, `@portal remove <name>` | Frames stay in place |
| `@portal list`, `@portal refresh` | `refresh` reads the blocks again |

Going in the side you stood on when making a portal, you come out of the side
you stood on when making the other. Portals may face different ways: the view,
your direction and your speed are all turned.

Blocks placed or broken by players update the view. If your own code changes
blocks, call `ipBlockChanged(location)` for each one, or use `@portal refresh`.

## For the best result

- Players need the resource pack (sent on join). Without it, nothing shows in
  the opening, and the text displays are invisible.
- Iris shader packs replace the core shaders, so the views do not show while one
  is on. Turn off "Improved transparency" in Video Settings if faces look see-through.
- Build both frames from the same block, with the floor at the same height
  compared to the opening.
- Keep linked portals within view distance of each other if you can. Further
  apart, the client still has to load chunks after the teleport.
- The view of a portal covers 24 blocks behind it, 12 to each side, 10 above and
  6 below. Keep other portals out of that space.

## How it works

The server sends the blocks to the GPU as text. A custom font has one glyph per
block texture, which points at the vanilla texture file. The resource pack
replaces the `core/text` shader.

1. **Snapshot** (`tc/snapshot.tc`): reads the blocks behind both portals once,
   over many ticks, and again for a layer when a block in it changes.
2. **Text** (`tc/views.tc`): every block face that can be seen becomes one glyph,
   on its own line. Its colour says where the face is and which way it points.
   Up to 300 faces go on each text display. The display's position tells the
   shader where the portal is, how big it is and which way it faces.
3. **Shader** (`shaders/text.vsh`, `shaders/text.fsh`): moves each glyph from where
   the display draws it to its place behind the portal. A face shows only where
   the line from the camera passes through the opening. Its depth is pulled to
   just behind the opening, so it covers the real world behind the portal. Past
   the last layer is sky, in the colour of the current sky and fog.
4. **Walking through** (`tc/viewer.tc`): when your eye passes the middle of the
   opening, it teleports you with your speed kept, ahead by your ping.

Every player sees the same displays. Each player's view is worked out on their
own GPU, every frame, so the view is always in step with the camera. The server
does no work while nothing changes.

Settings are in `tc/config.tc`. They load when the plot starts, so restart the
plot after changing them.

## Limits

- Players, mobs and items are not visible through a portal, only blocks.
- You cannot use or break blocks through a portal.
- Portals are upright; none in the floor or ceiling.
- Full blocks, slabs, carpets, snow, water, lava and plants show. Stairs show as
  full blocks. Fences, walls, panes, doors, torches and other small shapes do
  not show.
- Light is the sky light of the current time of day, not the light at the other
  portal. Grass, leaves and water use one tint, not the biome's.
- The view is drawn for cameras up to 96 blocks from the portal.

## Resource pack

```bash
python3 tools/build_pack.py
```

Needs the Minecraft 26.3 client jar (found in the usual launcher folders, or
`--jar`) and `glslc`. It compiles the shaders under every define set the game
uses, builds the face font and writes `tc/blocks.tc` (the block table) and
`build/portals-pack-<hash>.zip`. The pack holds no textures, so it works with
any texture pack loaded over it.

The zip is hosted on the `pack-dist` branch, and players get it on join from the URL
in `ipPackUrl()` (`tc/pack.tc`). After changing the pack, push the new zip there and
update the URL.

## Test

```bash
python3 tools/test_views.py
```

Runs the compiled code in a small DiamondFire simulator (`tools/dfsim.py`). It
then plays the client's part: it lays out the text displays like Minecraft does,
runs each glyph corner through a copy of the vertex shader in float32, and
ray-traces the faces from eyes in front of the portal. Every ray must hit the
same block face as a ray through a real portal. It cannot test the real GPU,
other mods or real plot CPU.
