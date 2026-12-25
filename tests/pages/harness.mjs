// Copyright (C) 2026, RTE (http://www.rte-france.com)
// SPDX-License-Identifier: Apache-2.0

// A page of this service, run for a test: the document the service renders and
// the scripts it names, in a DOM without a browser. The node behind it answers
// when the test says so, because what these tests are about is the order things
// arrive in.
//
// The documents come from tests/test_page_scripts.py, which renders them with
// the application the rest of the suite uses.

import { readFileSync } from "node:fs";
import path from "node:path";
import vm from "node:vm";

import { JSDOM, VirtualConsole } from "jsdom";

const STATIC = new URL("../../app/ui/static/", import.meta.url);
const RENDERED = process.env.SEAPATH_WEBUI_PAGES;
if (!RENDERED) {
  throw new Error("Run these through pytest: tests/test_page_scripts.py.");
}

// What the application answered to the readings the pages make, by path.
export const recorded = JSON.parse(
  readFileSync(path.join(RENDERED, "answers.json"), "utf8")
);

const samples = JSON.parse(
  readFileSync(path.join(RENDERED, "samples.json"), "utf8")
);

// One of what the service answers, by the name of its model, with the fields a
// test is about.
export function sample(model, fields = {}) {
  if (!samples[model]) {
    throw new Error("No sample of " + model + ".");
  }
  Object.keys(fields).forEach((field) => {
    if (!(field in samples[model])) {
      throw new Error(model + " has no field " + field + ".");
    }
  });
  return { ...structuredClone(samples[model]), ...fields };
}

// An answer the test gives when it wants to.
export function later() {
  const answer = {};
  answer.promise = new Promise((resolve, reject) => {
    answer.arrives = resolve;
    answer.fails = reject;
  });
  answer.promise.catch(() => {});
  return answer;
}

export function refusal(status, message) {
  return { refused: status, message };
}

// The node: what each request is answered, and what was asked.
class Node {
  constructor(answers) {
    this.table = new Map(Object.entries(answers));
    this.asked = [];
    this.down = false;
  }

  answers(request, answer) {
    this.table.set(request, answer);
  }

  sent(request) {
    return this.asked.filter((item) => item.request === request);
  }

  async fetch(url, options = {}) {
    const asked = String(url).replace(/^api\/v1/, "");
    const request = (options.method || "GET") + " " + asked;
    this.asked.push({
      request,
      body: typeof options.body === "string" ? JSON.parse(options.body) : undefined,
      headers: options.headers,
    });
    if (this.down) {
      throw new TypeError("Failed to fetch");
    }
    const known = this.table.has(request)
      ? request
      : request.replace(/[?&]fresh=1$/, "");
    // Nothing was said about it: it is still on its way when the test ends.
    let answer = this.table.has(known)
      ? this.table.get(known)
      : new Promise(() => {});
    if (typeof answer === "function") {
      answer = answer();
    }
    answer = await answer;
    if (answer && answer.refused) {
      return {
        ok: false,
        status: answer.refused,
        statusText: "",
        json: async () => ({ error: { code: "refused", message: answer.message } }),
      };
    }
    return { ok: true, status: 200, json: async () => structuredClone(answer) };
  }
}

function streamClass(streams) {
  return class EventSource {
    constructor(url) {
      this.url = String(url);
      this.closed = false;
      this.listeners = {};
      streams.push(this);
    }

    addEventListener(type, listener) {
      this.listeners[type] = listener;
    }

    close() {
      this.closed = true;
    }

    // What the test makes the node do. A closed connection hears nothing.
    opens() {
      if (!this.closed && this.onopen) {
        this.onopen({});
      }
    }

    says(...events) {
      events.forEach((event) => {
        if (!this.closed) {
          this.onmessage({ data: JSON.stringify(event) });
        }
      });
    }

    ends(final) {
      if (!this.closed) {
        this.listeners.state({ data: JSON.stringify(final) });
      }
    }

    drops() {
      if (!this.closed) {
        this.onerror({});
      }
    }
  };
}

// Lets everything already answered be drawn.
export async function settled() {
  for (let round = 0; round < 20; round += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
}

export async function open(test, name, options = {}) {
  const { role = "admin", answers = {}, kept = {}, query = "" } = options;
  const node = new Node(answers);
  node.down = Boolean(options.down);
  const streams = [];
  const errors = [];
  const timers = new Map();
  let timer = 0;

  const console = new VirtualConsole();
  // Leaving the page is what a session that ended does, and no DOM does it.
  console.on("jsdomError", (error) => {
    if (error.type !== "not-implemented") {
      errors.push(error);
    }
  });

  const dom = new JSDOM(
    readFileSync(path.join(RENDERED, name + "." + role + ".html"), "utf8"),
    {
      url: "https://node.example/" + name + query,
      runScripts: "dangerously",
      pretendToBeVisual: false,
      virtualConsole: console,
      beforeParse(window) {
        window.fetch = (url, request) => node.fetch(url, request);
        window.EventSource = streamClass(streams);
        window.ResizeObserver = class {
          observe() {}
          unobserve() {}
          disconnect() {}
        };
        window.matchMedia = () => ({
          matches: false,
          addEventListener() {},
          removeEventListener() {},
        });
        window.Element.prototype.scrollIntoView = () => {};
        // The one piece of layout the pages ask about: whether an element, or
        // a panel above it, is hidden.
        Object.defineProperty(window.HTMLElement.prototype, "offsetParent", {
          get() {
            return this.closest("[hidden]") ? null : window.document.body;
          },
        });
        window.setTimeout = (run, wait) => {
          timer += 1;
          timers.set(timer, { run, wait: wait || 0 });
          return timer;
        };
        window.clearTimeout = (id) => timers.delete(id);
        window.setInterval = () => 0;
        // Only used here to measure what is on screen, and nothing is.
        window.requestAnimationFrame = () => 0;
        window.cancelAnimationFrame = () => {};
        Object.entries(kept).forEach(([key, value]) =>
          window.sessionStorage.setItem(key, value)
        );
      },
    }
  );
  const { window } = dom;
  const { document } = window;

  const unhandled = (reason) => errors.push(reason);
  process.on("unhandledRejection", unhandled);
  test.after(() => {
    process.off("unhandledRejection", unhandled);
    window.close();
  });

  const run = (code, filename) =>
    new vm.Script(code, { filename }).runInContext(dom.getInternalVMContext());
  document.querySelectorAll("script[src]").forEach((script) => {
    const file = script.getAttribute("src").replace(/^static\/|\?.*$/g, "");
    if (!file.startsWith("vendor/")) {
      run(readFileSync(new URL(file, STATIC), "utf8"), file);
    }
  });
  await settled();

  const page = {
    window,
    document,
    node,
    streams,
    errors,
    run,

    element(id) {
      const found = document.getElementById(id);
      if (!found) {
        throw new Error("This page has no element " + id + ".");
      }
      return found;
    },

    text(id) {
      return page.element(id).textContent.trim();
    },

    // Whether an operator sees it: neither it nor anything above it is hidden.
    shown(id) {
      return page.element(id).closest("[hidden]") === null;
    },

    buttons(label, under = document) {
      return [...under.querySelectorAll("button")].filter(
        (button) => button.textContent.trim() === label
      );
    },

    // A click an operator can make: a disabled control takes none.
    async click(target) {
      const control = typeof target === "string" ? page.element(target) : target;
      if (control.disabled) {
        throw new Error("Disabled: " + control.textContent.trim());
      }
      control.click();
      await settled();
    },

    async choose(id, value) {
      const control = page.element(id);
      control.value = value;
      control.dispatchEvent(new window.Event("change", { bubbles: true }));
      await settled();
    },

    // The timers due within that many milliseconds, run once.
    async elapse(milliseconds) {
      const due = [...timers].filter(([, item]) => item.wait <= milliseconds);
      due.forEach(([id]) => timers.delete(id));
      due.forEach(([, item]) => item.run());
      await settled();
    },

    // What this tab remembers, for the page opened after this one.
    kept() {
      return Object.fromEntries(
        Object.keys(window.sessionStorage).map((key) => [
          key,
          window.sessionStorage.getItem(key),
        ])
      );
    },
  };
  return page;
}
