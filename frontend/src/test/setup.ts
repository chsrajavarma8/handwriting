import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

afterEach(() => cleanup());

// jsdom has no working object URLs (Vitest's shim cannot read jsdom Blobs).
URL.createObjectURL = () => "blob:mock";
URL.revokeObjectURL = () => {};
