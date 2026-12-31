// Draws every app's icon files from the .svg beside this. Needs Playwright:
//   NODE_PATH=$(npm root -g) node icons/make.js          (add a name for just one app)
// After changing a drawing, also raise the ?v= on that app's icon addresses
// (manifest, index.html, sw.js): phones only look again when the address is new.
const fs = require("fs"), path = require("path");
const { chromium } = require("playwright");

const ROOT = path.join(__dirname, "..");
const APPS = {
  cinequeue: "cinequeue-pwa/static",
  bookworm: "bookworm/frontend/public",
  tally: "tally-pwa/static",
  stride: "stride/static",
  attic: "attic/static",
  acorn: "acorn/static",
  latchkey: "latchkey/static",
  "tally-coin": "icons/tally-coin", // a spare; README.md says how to use it
};

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage();
  for (const [name, folder] of Object.entries(APPS).filter(([n]) => !process.argv[2] || n === process.argv[2])) {
    const art = fs.readFileSync(path.join(__dirname, `${name}.svg`), "utf8");
    // Android cuts the maskable one to its own shape, so that fills the square.
    // The other is used as it is, so it's already round and closer in.
    const round = art.replace('viewBox="0 0 108 108"', 'viewBox="18 18 72 72"')
      .replace(/<rect width="108" height="108"/, '<clipPath id="round"><circle cx="54" cy="54" r="36"/></clipPath><g clip-path="url(#round)">$&')
      .replace("</svg>", "</g></svg>");
    fs.mkdirSync(path.join(ROOT, folder), { recursive: true });
    for (const size of [192, 512]) {
      for (const [suffix, svg] of [["", round], ["-maskable", art]]) {
        await page.setViewportSize({ width: size, height: size });
        await page.setContent(`<style>*{margin:0}svg{display:block;width:100vw;height:100vh}</style>${svg}`);
        await page.screenshot({ path: path.join(ROOT, folder, `icon-${size}${suffix}.png`), omitBackground: !suffix });
      }
    }
    if (name === "bookworm") fs.writeFileSync(path.join(ROOT, folder, "favicon.svg"), round);
  }
  await browser.close();
})();
