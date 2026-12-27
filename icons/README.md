# App icons

One drawing for each app, and `make.js`, which turns them into the files the apps
use. In a drawing, keep everything within 36 of the centre (54, 54): a phone cuts
off the rest.

`tally-coin` is a spare for Tally, one big coin. To use it, copy its files over and
raise the `?v=` on Tally's icon addresses (`manifest.json`, `index.html`, `sw.js`):

    cp icons/tally-coin/*.png tally-pwa/static/
