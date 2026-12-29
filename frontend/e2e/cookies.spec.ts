import { expect, test } from "@playwright/test";

// Cookies on localhost are shared by every project on the computer, so there can be very many.
// Needs the server as the Docker image starts it: node --max-http-header-size=262144 server.js
test("pages and the API answer when the browser sends many cookies of other projects", async ({ request }) => {
  const Cookie = Array.from({ length: 60 }, (_, i) => `other${i}=${"x".repeat(3000)}`).join("; ");
  expect((await request.get("/login", { headers: { Cookie } })).status()).toBe(200);
  expect((await request.get("/api/health", { headers: { Cookie } })).status()).toBe(200);
  expect((await request.get("/api/auth/me", { headers: { Cookie } })).status()).toBe(401);
});
