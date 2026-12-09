export function helper(...args) {
  return args.length;
}

export class Widget {
  #count = 0;
  static create() {
    return new Widget();
  }
  render() {
    return `<div>${this.#count}</div>`;
  }
}
