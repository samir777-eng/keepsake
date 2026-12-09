// utilities: a comment with { an open brace and a `backtick
import { Base, type Iface } from "./types";

export function add(a: number, b: number): number {
  return a + b;
}

export const twice = (n: number) => add(n, n);

export const url = `${"http"}://example//path/${`nested ${add(1, 2)}`}`;

const re = /\/\/[a-z{]+/g; /* a block comment with } */

export default class Store<T> extends Base implements Iface {
  private items: T[] = [];
  constructor() {
    super();
  }
  get size(): number {
    return this.items.length;
  }
  async load(id: string): Promise<T> {
    const parse = (s: string) => JSON.parse(s);
    return parse(this.fetch(id));
  }
  fetch(id: string): string {
    return `${id}/${twice(2)}` + re.source;
  }
}
