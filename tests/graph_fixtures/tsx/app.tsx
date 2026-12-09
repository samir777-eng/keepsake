import { Button } from "./components/Button";
import Ui from "./components/Button";
import * as Parts from "./components/Parts";
import { useState } from "react";

export default function App() {
  const [n, setN] = useState<number>(0);
  const label = `count: ${n > 1 ? `${n} items` : "one // item"}`;
  const handle = () => setN(n + 1);
  return (
    <>
      <Parts.Header title={label} />
      <Button label="x" onClick={handle} />
      {n > 2 ? <Ui.Card>{<Parts.Badge count={n} />}</Ui.Card> : null}
      <p>it's {"{"} fine, isn't it</p>
    </>
  );
}

function Footer() {
  return <footer>{App.name}</footer>;
}
