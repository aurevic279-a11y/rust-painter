# Rust Painter

Paints pictures on signs in the game Rust. A Windows program written in Python: load a picture, mark the sign and the palette on the screen, and it moves the mouse and paints the picture for you.

[Русская версия](README.ru.md)

## Features

- Paints in long strokes and fills the background in one motion.
- Measures the canvas of the sign and sets the brush size, spacing and opacity by itself.
- Pauses with F8 and continues from the same place after a stop or a restart.
- Compares the finished painting with the plan and repaints missed dots.
- Can crop and rotate the picture, limit the number of colors and smooth colors (dithering).
- Interface in English and Russian: the **EN / RU** switch is at the bottom of the window, and the choice is remembered.

## Getting started

1. Install [Python](https://www.python.org/downloads/). Tick "Add Python to PATH" in the installer.
2. On this page press **Code → Download ZIP** and unpack the archive.
3. Run `start.bat`. It installs the only dependency, Pillow, by itself.

## How to paint

1. Switch Rust to borderless window mode and open a sign.
2. Press "Open picture…".
3. Press "Set up (with F9)", then point the mouse and press F9 at four places: top left corner of the sign, bottom right corner, first palette cell, last palette cell.
4. Choose the width. 64 is enough for a first try.
5. Press "Paint", switch to Rust and press F9.

| Key | What it does |
|---|---|
| F9 | save a point or start |
| F8 | pause and continue (jerking the mouse also pauses) |
| F10 | stop |

If dots go missing, raise the delay. More details are in `INSTRUCTIONS.txt`.

## How it works

**1. Reading the palette.** The program has no built-in color table. From the first and the last palette cell it calculates the centers of all cells and averages 5 × 5 screen pixels around each one.

**2. Reducing the colors.** The picture is resized to a grid of dots with the proportions of the sign. A dot is at least 2 screen pixels wide, and the grid is at most 512 dots wide. Every dot gets the nearest palette color. The distance is measured in YUV, and a difference in hue counts three times as much as a difference in brightness; otherwise dark gray areas become patches of green and maroon, because the palette has few grays. Optional steps:

- Floyd-Steinberg dithering (this uses Pillow's own color matching);
- a color limit, which keeps the most used colors and converts the picture again;
- removal of single dots that have no neighbor of the same color.

**3. Planning the strokes.** Colors are painted one after another. When a color is painted, a stroke may run across dots that a later color will cover anyway, but never across finished or transparent dots. This joins many short pieces into long strokes. The end of one stroke is connected to the next without releasing the button if the way between them is free.

The cost of a plan is counted in mouse steps:

- each color is planned both by rows and by columns, and the cheaper variant is used;
- several color orders are compared: most used first, light to dark, dark to light and, with up to 40 colors besides the background, a greedy order that picks the color that gains the most from being painted now. The cheapest one wins.

**4. Filling the background.** The most used color is the background and is painted first, as a continuous snake. If the picture covers a full rectangle and it is cheaper, the program uses a big brush up to 12 dots wide for this and outlines the edge with the small brush.

**5. Setting the brush.** The program finds the brush panel relative to the palette and selects the square brush. It sets spacing 0.14, opacity 1.00 and the calculated size: one dot plus a small overlap, so that there are no gaps. It types the values. If the game does not accept typing, it drags the sliders. After each value it reads the slider back from the screen, and stops with a message if the value is wrong.

**6. Measuring the canvas.** Signs have different canvas resolutions. Before painting, the program puts one square of a known brush size in the middle of the sign, compares screenshots taken before and after, and calculates the resolution from the size of the square. The painting covers the square later.

**7. Painting, pause and resume.** Painting runs in a separate thread and sends mouse events through the Windows `SendInput` function. F8 pauses it, and so does moving the mouse more than 40 pixels away from where the program left it. After a pause the brush and the color are set again and the interrupted stroke is repeated. The plan and the position are saved to a file every 10 seconds, so a painting can be continued after a restart.

**8. Checking and repairing.** At the end the program takes a screenshot of the sign. The median color of all dots that should have the same color shows what this color looks like in the game. A dot counts as missed if it is far from its own color and clearly closer to another one. Only the missed dots are repainted, in two passes at most. This step needs the automatic brush setup.

## About bans

The program moves the mouse, presses keys and looks at the screen. It does not touch the game's files or memory. It is still automation, and the developers of the game have not approved it, so there is no guarantee that you will not be punished for using it. Check the rules of your server. Use it at your own risk.

This is an unofficial project and is not affiliated with Facepunch Studios.

Built with the help of Claude Code.

## License

[MIT](LICENSE)
