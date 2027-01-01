// Serves a build the way Vercel does, so the page tests also test vercel.json:
// a file that exists is sent as it is, then the rewrites are tried, and
// anything left is a 404. `vite preview` sends index.html for every unknown
// address, so a missing rule would go unnoticed there.
import { createServer } from "node:http";
import { readFileSync, statSync } from "node:fs";
import { extname } from "node:path";
import { fileURLToPath } from "node:url";

const TYPES = {
  ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css",
  ".svg": "image/svg+xml", ".png": "image/png", ".json": "application/json",
};

/** `dir` is a file URL ending in "/". */
export async function servePages(dir, port) {
  const { rewrites } = JSON.parse(readFileSync(new URL("../vercel.json", import.meta.url), "utf8"));
  const rules = rewrites.map(({ source, destination }) => {
    // Vercel also allows :name in a source. This handles plain patterns only.
    if (/(^|[^?]):/.test(source)) throw new Error(`page-server: cannot read the rule ${source}`);
    return { matches: new RegExp(`^${source}$`), destination };
  });
  const fileAt = (path) => {
    const url = new URL(`.${path === "/" ? "/index.html" : path}`, dir);
    if (!url.href.startsWith(dir.href)) return null;
    return statSync(url, { throwIfNoEntry: false })?.isFile() ? fileURLToPath(url) : null;
  };
  const server = createServer((req, res) => {
    const path = new URL(req.url, "http://local").pathname;
    const file = fileAt(path) ?? fileAt(rules.find((r) => r.matches.test(path))?.destination ?? path);
    if (!file) return res.writeHead(404, { "content-type": "text/plain" }).end("Not found");
    res.writeHead(200, { "content-type": TYPES[extname(file)] ?? "application/octet-stream" }).end(readFileSync(file));
  });
  await new Promise((resolve, reject) => server.once("error", reject).listen(port, "127.0.0.1", resolve));
  return server;
}
