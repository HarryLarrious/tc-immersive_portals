# tc-immersive_portals

See-through portals for DiamondFire, written in Terracotta (1.0.0-beta.10). You
see the other side in 3D through the opening and walk through without a loading
screen. The view is made only of client-side blocks (player action **Display
Block**), so every player gets their own view and nothing real is changed.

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

- The frame must be solid and at least 1 block wide on every side, as it hides
  the edges of the view.
- Build both frames from the same block, with the floor at the same height
  compared to the opening.
- Keep linked portals within view distance of each other if you can. Further
  apart, the client still has to load chunks after the teleport.
- The view of a portal covers 16 blocks behind it, 8 to each side, 6 above and 4
  below. Keep other portals out of that space.

## How it works

1. **Snapshot** (`tc/snapshot.tc`): reads the blocks on both sides once, over
   many ticks. It stores how far each block repeats sideways and upwards, so a
   whole run is one action, and leaves out blocks that already match.
2. **View** (`tc/render.tc`): through a rectangular opening, the visible part of
   each layer is a rectangle. No raycasts are needed, only 16 rectangles, and
   only the strips that changed since the last tick are sent.
3. **Loop** (`tc/viewer.tc`): when your eye passes the middle of the opening, it
   draws the way back, then teleports you with your speed kept. It lands you
   ahead by your ping. Nothing is calculated while you stand still.

Settings are in `tc/config.tc`. They load when the plot starts, so restart the
plot after changing them.

## Limits

- Players, mobs and items are not visible through a portal, only blocks.
- You cannot use or break blocks through a portal.
- Portals are upright; none in the floor or ceiling.
- Past the end of the view is a painted sky. It matches a clear day, not night,
  rain or sunset.

## Sky pack

```bash
python3 tools/build_pack.py
```

Writes `build/portals-pack-<hash>.zip` for Minecraft 26.3. It turns **orange glazed
terracotta** into sky, so do not build with that block. The end of the view uses
it, each facing being a height in the sky.

The zip is hosted on the `pack-dist` branch, and players get it on join from the URL
in `ipPackUrl()` (`tc/pack.tc`). After changing the pack, push the new zip there and
update the URL. Without the pack the end of the view looks like orange terracotta; to go
without one, set `ip.backdrop` in `tc/config.tc` to a block name.

## Test

```bash
python3 tools/test_portals.py
```

Runs the compiled code in a small DiamondFire simulator (`tools/dfsim.py`),
walks a player around and through portals, and checks by raycast that the client
shows what a real portal would. It cannot test client timing, chunk loading or
real plot CPU.
