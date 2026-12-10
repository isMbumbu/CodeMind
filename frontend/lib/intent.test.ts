import { describe, expect, it } from "vitest";
import type { CodeNode } from "./api";
import { classifyInvestigation, exactMatch } from "./intent";

const context = { repoFullName: "acme/shop", paths: new Set(["src/auth/login.py", "web/app.ts"]) };
const auto = (text: string) => classifyInvestigation(text, "auto", context);

describe("classifyInvestigation", () => {
  it("sends pull requests and commit ranges to Change Risk", () => {
    expect(auto("https://github.com/acme/shop/pull/42")).toEqual({
      kind: "change",
      input: "https://github.com/acme/shop/pull/42",
    });
    expect(auto("#42")).toEqual({ kind: "change", input: "#42" });
    expect(auto("PR 42")).toEqual({ kind: "change", input: "#42" });
    expect(auto("pull request #7")).toEqual({ kind: "change", input: "#7" });
    expect(auto("main...feature/login")).toEqual({ kind: "change", input: "main...feature/login" });
  });

  it("explains a pull request link to another repository instead of guessing", () => {
    const result = auto("https://github.com/other/repo/pull/1");
    expect(result.kind).toBe("invalid");
  });

  it("opens Change Impact on a file the repository has", () => {
    expect(auto("src/auth/login.py")).toEqual({ kind: "target", key: "file:src/auth/login.py", mode: "impact" });
    expect(auto("./src/auth/login.py:12")).toEqual({ kind: "target", key: "file:src/auth/login.py", mode: "impact" });
    expect(classifyInvestigation("web/app.ts", "trace", context)).toEqual({
      kind: "target",
      key: "file:web/app.ts",
      mode: "trace",
    });
  });

  it("looks up names and routes in the code graph, falling back to a question only in auto", () => {
    expect(auto("authenticate_user()")).toEqual({
      kind: "lookup",
      query: "authenticate_user",
      mode: "impact",
      fallbackToQuestion: false,
    });
    // A plain word: try it as a name, otherwise it is a question.
    expect(auto("authentication")).toMatchObject({ kind: "lookup", fallbackToQuestion: true });
    expect(auto("Signer.sign")).toMatchObject({ kind: "lookup", query: "Signer.sign" });
    expect(auto("POST /api/orders")).toMatchObject({ kind: "lookup", query: "POST /api/orders" });
    expect(classifyInvestigation("payment processing", "trace", context)).toEqual({
      kind: "lookup",
      query: "payment processing",
      mode: "trace",
      fallbackToQuestion: false,
    });
  });

  it("treats everything else as a question about the code", () => {
    expect(auto("I want to change the authentication flow. What depends on it?")).toEqual({
      kind: "question",
      text: "I want to change the authentication flow. What depends on it?",
    });
    expect(classifyInvestigation("Signer.sign", "understand", context)).toEqual({
      kind: "question",
      text: "Signer.sign",
    });
  });

  it("asks for something when the input is empty or not a pull request in review mode", () => {
    expect(auto("   ").kind).toBe("invalid");
    expect(classifyInvestigation("how does login work", "change", context).kind).toBe("invalid");
    expect(classifyInvestigation("PR 12", "change", context)).toEqual({ kind: "change", input: "PR 12" });
  });
});

const node = (over: Partial<CodeNode>): CodeNode => ({
  key: "sym:x",
  type: "symbol",
  name: "x",
  kind: null,
  path: "x.py",
  line: 1,
  end_line: 2,
  signature: null,
  test: false,
  ...over,
});

describe("exactMatch", () => {
  it("picks the one definition, route or file the query names", () => {
    const sign = node({ key: "sym:s.py#Signer.sign", name: "Signer.sign" });
    const signer = node({ key: "sym:s.py#Signer", name: "Signer" });
    expect(exactMatch([signer, sign], "Signer.sign")).toBe(sign);
    expect(exactMatch([signer, sign], "sign()")).toBe(sign);
    const route = node({ key: "route:POST /api/orders", type: "route", name: "POST /api/orders" });
    expect(exactMatch([route], "post /api/orders")).toBe(route);
    expect(exactMatch([route], "/api/orders")).toBe(route);
    expect(exactMatch([route], "GET /api/orders")).toBeNull();
    const file = node({ key: "file:web/app.ts", type: "file", name: "app.ts", path: "web/app.ts" });
    expect(exactMatch([file], "app.ts")).toBe(file);
  });

  it("returns nothing for partial or ambiguous matches, so the developer chooses", () => {
    const a = node({ key: "sym:a.py#load", name: "load", path: "a.py" });
    const b = node({ key: "sym:b.py#load", name: "load", path: "b.py" });
    expect(exactMatch([a, b], "load")).toBeNull();
    expect(exactMatch([node({ name: "loader" })], "load")).toBeNull();
    const inTest = node({ key: "sym:t.py#load", name: "load", path: "tests/t.py", test: true });
    expect(exactMatch([a, inTest], "load")).toBe(a);
  });
});
