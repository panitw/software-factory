import { copyFileSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { extname, join } from "node:path";
import type { Reporter, TestCase, TestResult } from "@playwright/test/reporter";

// Puts what each test recorded where `factoryctl proof run` looks (software-factory v2.24):
//   $FACTORY_PROOF_DIR/<EC-n[_EC-m...]>/<file>, one folder per test, named by the Edge-Case Matrix rows it covers,
//   with an empty file FAILED in it when the test failed.
// $FACTORY_PROOF_TESTS is a JSON list of {ec, file, test, level}, from the Intent's coverage.json.
export type ProofTest = { ec: string; file: string; test: string; level: string };

export function proofTests(): ProofTest[] {
  const path = process.env.FACTORY_PROOF_TESTS;
  return path ? JSON.parse(readFileSync(path, "utf-8")) : [];
}

const EXTENSIONS: Record<string, string> = {
  "image/png": ".png",
  "image/jpeg": ".jpg",
  "video/webm": ".webm",
  "application/json": ".json",
  "application/zip": ".zip",
  "text/plain": ".txt",
};
// A file name's part: whole words of `text`, up to `max` characters.
const slug = (text: string, max: number) => {
  const words = text.replace(/[^\p{L}\p{N}]+/gu, "-").replace(/^-+|-+$/g, "");
  if (words.length <= max) return words;
  const cut = words.slice(0, max + 1).lastIndexOf("-");
  return words.slice(0, cut > 0 ? cut : max);
};
// The folder names the rows already, so a title that starts with them doesn't repeat them.
const withoutRows = (title: string) => title.replace(/^\W*(?:EC-\d+\W+)+/, "") || title;

export default class ProofReporter implements Reporter {
  private readonly tests = proofTests();
  private readonly used = new Map<string, number>();

  onTestEnd(test: TestCase, result: TestResult): void {
    const dir = process.env.FACTORY_PROOF_DIR;
    if (!dir || result.status === "skipped") return;
    const file = test.location.file.replaceAll("\\", "/");
    const title = test.titlePath().join(" ");
    const ecs = [
      ...new Set(this.tests.filter((t) => file.endsWith(`/${t.file}`) && title.includes(t.test)).map((t) => t.ec)),
    ].sort((a, b) => Number(a.slice(3)) - Number(b.slice(3)));
    if (!ecs.length) return;
    const folder = join(dir, ecs.join("_"));
    mkdirSync(folder, { recursive: true });
    if (result.status !== test.expectedStatus) writeFileSync(join(folder, "FAILED"), "");
    const bytes = (item: TestResult["attachments"][number]) => item.body ?? (item.path ? readFileSync(item.path) : undefined);
    const shots = result.attachments.filter((item) => item.name.startsWith("shot ")).map(bytes);
    for (const item of result.attachments) {
      // Playwright's own last screenshot, when proofShot took the same picture
      if (item.name === "screenshot" && shots.some((shot) => shot && bytes(item)?.equals(shot))) continue;
      const ext = (item.path && extname(item.path)) || EXTENSIONS[item.contentType] || ".bin";
      const base = `${slug(withoutRows(test.title), 32)}-${slug(item.name, 26)}`;
      const n = (this.used.get(join(folder, base + ext)) ?? 0) + 1;
      this.used.set(join(folder, base + ext), n);
      const target = join(folder, n > 1 ? `${base}-${n}${ext}` : base + ext);
      if (item.path) copyFileSync(item.path, target);
      else if (item.body) writeFileSync(target, item.body);
    }
  }

  printsToStdio(): boolean {
    return false;
  }
}
