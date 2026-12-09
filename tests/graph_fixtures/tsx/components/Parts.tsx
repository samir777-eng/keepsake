export function Header({ title }: { title: string }) {
  const style = { color: "red" };
  return (
    <header style={style}>
      <h1>{title}</h1>
      {/* a comment with <Fake/> inside */}
      {title.length > 3 && <Badge count={title.length} />}
    </header>
  );
}

export const Badge = ({ count }: { count: number }) => <span>{count > 9 ? "9+" : count}</span>;
