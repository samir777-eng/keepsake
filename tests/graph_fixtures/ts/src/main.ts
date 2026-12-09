import type { Iface } from "@/lib/types";
import { Store, add, Color } from "@lib/index";
import * as util from "./lib/util";

export async function run(): Promise<number> {
  const s = new Store<number>();
  const mod = await import("./lib/types");
  const n = add(1, 2) / 2; // a division after a call
  util.twice(n);
  return n > 1 ? Color.Red : Color.Green;
}

let unused: Iface | null = null;
