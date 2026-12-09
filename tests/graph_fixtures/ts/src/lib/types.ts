export interface Iface {
  load(id: string): Promise<unknown>;
}

export type Id = string | number;

export enum Color {
  Red,
  Green,
}

export abstract class Base {
  abstract fetch(id: string): string;
}
