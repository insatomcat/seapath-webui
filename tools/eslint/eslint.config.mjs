// Copyright (C) 2026, RTE (http://www.rte-france.com)
// SPDX-License-Identifier: Apache-2.0

// The pages are plain scripts, loaded one after the other, and each leaves at
// most one name for the others: `const API = (function () {`. Those names are
// read from the files, so a page calling one that no file declares is an error.

import { readdirSync, readFileSync } from "node:fs";

import js from "@eslint/js";
import globals from "globals";

const PAGES = new URL("../../app/ui/static/", import.meta.url);

// What the scripts under `vendor/` declare.
const VENDOR = { Terminal: "readonly", FitAddon: "readonly" };

const shared = Object.fromEntries(
  readdirSync(PAGES)
    .filter((name) => name.endsWith(".js"))
    .flatMap((name) => [
      ...readFileSync(new URL(name, PAGES), "utf8").matchAll(/^const (\w+) =/gm),
    ])
    .map((match) => [match[1], "readonly"])
);

export default [
  { ignores: ["app/ui/static/vendor/**"] },
  {
    files: ["app/ui/static/*.js"],
    languageOptions: {
      sourceType: "script",
      ecmaVersion: 2022,
      globals: { ...globals.browser, ...shared, ...VENDOR },
    },
    linterOptions: { reportUnusedDisableDirectives: "error" },
    rules: {
      ...js.configs.recommended.rules,
      // `!= null` is the one that means neither null nor undefined.
      eqeqeq: ["error", "always", { null: "ignore" }],
      // The declaration of a shared name is the file that defines it.
      "no-redeclare": ["error", { builtinGlobals: false }],
      // A shared name is used by another file, and a `catch` that says in a
      // comment why it stays silent names its error all the same.
      "no-unused-vars": ["error", { vars: "local", caughtErrors: "none" }],
    },
  },
];
