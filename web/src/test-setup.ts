// Runs before the tests: clears the page after every test, so one test's screen can't leak
// into the next one.
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

afterEach(() => {
  cleanup();
});
