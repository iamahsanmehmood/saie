# Case study: the Robie House from 25 scanned drawings

![The finished model of the Robie House](images/house.jpg)

An AI agent got 25 scanned sheets of Frank Lloyd Wright's Robie House (Chicago, 1910) and one request: build a complete, accurate model, inside and outside, and prove that it matches the drawings. It worked with SAIE, offline, without SketchUp.

**[Watch the film and read the whole story](https://openskp.com/blog/robie-house-from-25-drawings.html)**

## Download

| File | What it is | Rights |
|---|---|---|
| [robie-house.skp](robie-house.skp) (3.2 MB) | The finished model, for SketchUp 2021 and later | MIT, like SAIE |
| [Sheets 1 to 14, PDF](https://openskp.com/assets/media/robie/robie-house-habs-il-1005-sheets-1-14.pdf) (10.5 MB) | Plans, elevations, sections, windows and furniture, drawn by the Historic American Buildings Survey in 1963 and 1967 | U.S. Government work, [no known restrictions](https://www.loc.gov/rr/print/res/114_habs.html) |
| [All 25 sheets](https://www.loc.gov/item/il0039/) | The full record HABS IL-1005 at the Library of Congress | See the Library's page |

Sheets 15 to 25 are later additions, ten of them a donated student project, so they are linked and not copied. The drawings are scans; the record has no DWG. The licence covers our model file. The design of the house is Wright's, and where copyright lasts 70 years after death it can run until the end of 2029.

## How it went

1. **Sort.** The agent looked at every sheet, wrote down what it shows, and decided which one rules when two disagree.
2. **Read.** It zoomed in 55 times until the dimensions could be read, and calibrated each sheet with them.
3. **Build.** First complete model after 58 minutes and 13 versions. After our review, a second round of 31 minutes corrected the building and added leaded glass and furniture from their own sheets.
4. **Check.** It compared the versions with the drawings, looked at pictures, and wrote a test that walks every stair.

![Versions 1, 4, 5 and 21 from the same camera](images/steps.jpg)

The final file has 759 closed solids, about 120 windows, six stairs, 25 tags and 26 scenes.

## How close it is

![The model laid over the main floor plan](images/main_floor.jpg)

Green is an edge within 50 mm of a drawn line, orange is farther away, red found no line. The last column is the same measurement with the model put in wrong places: a busy drawing has a line near almost everything.

| Drawing | Edges within 50 mm | By chance |
|---|---|---|
| Ground floor plan | 86 % | 7 % |
| Main floor plan | 95 % | 9 % |
| Third floor plan, north half | 93 % | 3 % |
| Third floor plan, south half | 75 % | 2 % |
| South elevation | 78 % | 31 % |
| North elevation | 71 % | 34 % |
| East elevation | 68 % | 33 % |
| West elevation | 65 % | 34 % |

The plans are strong proof. The elevations are weaker, because they are full of drawn brick courses.

![The south elevation as drawn, and the model from the same side](images/south.jpg)

### Repeat the measurement

Install SAIE from source, download the PDF above, and run:

```bash
python examples/robie-house/compare.py robie-house-habs-il-1005-sheets-1-14.pdf --pictures out
```

The table was measured on the original scans. The PDF gives the same numbers within about four points. [calibrations.json](calibrations.json) holds the matching points of every drawing.

## The drawings matched, and the house was wrong

![Version 6 with a floating third floor, and version 7](images/floating.jpg)

In version 6 the third floor hovered 450 mm above the walls, and the drawing comparisons hardly noticed. The agent saw it in a picture. Later its own walking test found that the main stair ended in a hole. It also found three stairs that were inside out while SAIE called them fine; `file_build` now warns about that.

**Corrected on 25 December 2026.** The first published file had one more fault, on the same stair: a part of the chimney block stood across the landing, half a metre high. The agent's test had walked straight through it. SAIE's own `file_walk` stops at solid parts and found it. The landing now has the two single steps that sheets 3 and 7 show, with 10 steps below and 3 above. Every number in the table above is still within a point of what it was.

**Updated on 26 December 2026.** The grain of the oak ran sideways on posts, chair backs and window frames. It now follows each piece of wood. No dimension changed, and the numbers above are the same.

## What is not proven

- The north half of the third floor sheet had to be stretched by about 4 % to agree with the other plans. Its score proves the layout, not the depth.
- The colours of the glass, most furniture positions and the ground around the house are assumptions.
- Doors are drawn open on the plans and closed in the model, so door leaves are left out of the comparison.
- Kitchen and bathroom fittings, gutters and flues are not built.

![The living room](images/living.jpg)

<sub>Drawings: Historic American Buildings Survey, HABS IL-1005, Library of Congress, Prints and Photographs Division. Pictures rendered in Blender from SAIE's GLB export. The agent, a Claude model, called SAIE's tools through a small script. It also had SAIE's guides and a page of working rules, and we reviewed its work once, between the two rounds.</sub>
