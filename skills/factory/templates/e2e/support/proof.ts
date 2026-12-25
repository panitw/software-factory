import { type APIRequestContext, type APIResponse, type Page, test as base } from "@playwright/test";

// Proof (software-factory v2.24). Write the suite's tests with this `test`, not @playwright/test's, and:
//   - an API test records every call it makes with `request`: method, URL, body, status and response;
//   - a UI test calls proofShot(page, "receipt shown") where its row's Then shows on the page.
// It records only while `factoryctl proof run` sets FACTORY_PROOF_DIR. Otherwise both do nothing, so the Quality
// Gate and the editor run the tests as they are. proof-reporter.ts puts the files where the factory looks.
export { expect } from "@playwright/test";

const RECORDING = !!process.env.FACTORY_PROOF_DIR;
const MAX_BODY = 20_000;
const METHODS = ["get", "post", "put", "patch", "delete", "head", "fetch"];

export async function proofShot(page: Page, name: string): Promise<void> {
  if (!RECORDING) return;
  await base.info().attach(`shot ${name}`, { body: await page.screenshot(), contentType: "image/png" });
}

type Call = { request: Record<string, unknown>; response: Record<string, unknown> };

// Headers are left out: they carry the credentials, and the proof is in the bodies and the status.
async function describe(method: string, options: Record<string, unknown>, response: APIResponse): Promise<Call> {
  const text = await response.text().catch(() => "");
  let body: unknown = text.length > MAX_BODY ? `${text.slice(0, MAX_BODY)}… (cut)` : text;
  try {
    if (text.length <= MAX_BODY) body = JSON.parse(text);
  } catch {
    // not JSON: kept as text
  }
  const sent = options.data ?? options.form;
  const verb = method === "fetch" ? String(options.method ?? "GET") : method;
  return {
    request: {
      method: verb.toUpperCase(),
      url: response.url(),
      ...(sent === undefined ? {} : { body: Buffer.isBuffer(sent) ? "(binary)" : sent }),
    },
    response: { status: response.status(), body },
  };
}

export const test = base.extend({
  request: async ({ request }, use, testInfo) => {
    if (!RECORDING) {
      await use(request);
      return;
    }
    const calls: Call[] = [];
    const recorded = new Proxy(request, {
      get(target, key) {
        const value = Reflect.get(target, key);
        if (typeof value !== "function") return value;
        if (!METHODS.includes(String(key))) return value.bind(target);
        return async (url: string, options: Record<string, unknown> = {}) => {
          const response: APIResponse = await value.call(target, url, options);
          calls.push(await describe(String(key), options, response));
          return response;
        };
      },
    }) as APIRequestContext;
    await use(recorded);
    if (calls.length) {
      await testInfo.attach("api calls", { body: JSON.stringify(calls, null, 2), contentType: "application/json" });
    }
  },
});
