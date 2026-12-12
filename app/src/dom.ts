// The only way the app builds DOM: elements, attributes and text nodes. Never markup (Review Focus 1).

type Attr = string | boolean | ((e: Event) => void);

/** Make an element. Strings become text nodes. Event handlers go only through `on:<event>` keys; an attribute whose
 *  name starts with `on` (onclick, ONERROR, ...) is refused, so note text can never become a handler. */
export function h<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  attrs: Record<string, Attr> = {},
  ...kids: (Node | string | null)[]
): HTMLElementTagNameMap[K] {
  const el = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs)) {
    if (name.startsWith("on:")) {
      if (typeof value !== "function") throw new TypeError(`${name} needs a function`);
      el.addEventListener(name.slice(3), value);
    } else if (/^on/i.test(name)) {
      throw new TypeError(`refused attribute ${name}: use "on:${name.slice(2).toLowerCase()}" with a function`);
    } else if (typeof value === "function") {
      throw new TypeError(`attribute ${name} cannot take a function`);
    } else if (value === true) {
      el.setAttribute(name, "");
    } else if (value !== false) {
      el.setAttribute(name, value);
    }
  }
  for (const kid of kids) {
    if (kid !== null) el.append(typeof kid === "string" ? document.createTextNode(kid) : kid);
  }
  return el;
}
