import assert from "node:assert/strict";

export type HttpError = { method: string; url: string; status: number; resource: string };
export type ConsoleError = { url: string; text: string; args: number };
const statuses = { 404: "404 (Not Found)", 409: "409 (Conflict)" };

// A declaration belongs to one browser page. Derive its URL before the action,
// independently of the response and console events that the browser emits.
export class BrowserErrors {
  private expected?: HttpError & { status: keyof typeof statuses };
  private official = false;
  private readonly baseURL: string;

  constructor(baseURL: string) {
    this.baseURL = baseURL;
  }

  declare(method: string, path: string, status: keyof typeof statuses) {
    assert(!this.official, "An official screenshot requires a zero-error flow");
    assert(!this.expected, "Only one failed fetch may be declared per negative case");
    const url = new URL(path, this.baseURL);
    assert.equal(url.origin, new URL(this.baseURL).origin);
    this.expected = { method, url: url.href, status, resource: "fetch" };
    return url.href;
  }

  officialScreenshot() {
    assert(!this.expected, "Negative cases cannot supply official screenshots");
    this.official = true;
  }

  verify(responses: HttpError[] = [], events: ConsoleError[] = []) {
    const expected = this.expected;
    assert.deepEqual(responses, expected ? [expected] : []);
    assert.deepEqual(events, expected ? [{
      url: expected.url, args: 0,
      text: "Failed to load resource: the server responded with a status of " + statuses[expected.status],
    }] : []);
  }
}
