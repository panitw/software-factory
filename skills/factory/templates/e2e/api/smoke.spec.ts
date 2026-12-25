import { expect, test } from "../support/proof";

// A smoke test: the API is up and answers. Point it at the App's health check, such as "/healthz".
test("the API answers", async ({ request }) => {
  const response = await request.get("/");
  expect(response.status()).toBeLessThan(500);
});
