import { copyFile, mkdir } from "node:fs/promises";

const output = new URL("./dist/", import.meta.url);
const images = new URL("screenshots/", output);
await mkdir(images, { recursive: true });

await Promise.all([
  ...["index.html", "styles.css", "robots.txt"].map((filename) =>
    copyFile(new URL(filename, import.meta.url), new URL(filename, output)),
  ),
  ...["workspace.png", "commit-history.png", "model-performance.png"].map(
    (filename) =>
      copyFile(
        new URL(`../docs/screenshots/${filename}`, import.meta.url),
        new URL(filename, images),
      ),
  ),
]);
