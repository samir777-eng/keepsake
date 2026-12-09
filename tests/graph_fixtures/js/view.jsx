import { Widget } from "./helper";

export default function View({ items }) {
  const total = items.length / 2;
  return (
    <ul title={`total ${total}`}>
      {items.map((it) => <li key={it.id}>{it.name} / {total}</li>)}
      <Widget.Slot />
    </ul>
  );
}
