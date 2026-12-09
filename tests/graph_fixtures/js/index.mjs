import { Widget } from "./helper.js";
export * as tools from "./lib.cjs";

export const make = async () => {
  const m = await import("./helper.js");
  return Widget.create() ?? m.helper();
};
