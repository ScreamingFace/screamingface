"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const { editSnippet } = require("../../portal/leaderboard-logic.js");

test("copyable edit code selects the exact run and leaves fields for its owner to fill", () => {
  for (const id of ["11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"]) {
    assert.equal(editSnippet(id), [
      "from screamingface import leaderboards",
      "",
      "# Uncomment and fill in the fields you want to change.",
      "leaderboards.edit(",
      '    "' + id + '",',
      '    # authors=["you@example.org"],',
      '    # paper_url="https://example.org/your-paper",',
      ")",
    ].join("\n"));
  }
});

test("rows without a score UUID do not offer edit code", () => {
  for (const value of [null, undefined, "", "recipe-name"]) assert.equal(editSnippet(value), null);
});
