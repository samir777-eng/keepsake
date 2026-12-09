import { handler } from "../server/api";
import data from "./data.json";

export function call(): unknown {
  return handler(data);
}
