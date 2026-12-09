import React from "react";

export interface ButtonProps {
  label: string;
  onClick?: () => void;
}

export const Button = ({ label, onClick }: ButtonProps) => {
  return <button className="btn" onClick={onClick}>{label}</button>;
};

export function Icon<T,>(props: { name: T }) {
  return <svg data-name={String(props.name)} />;
}

export const identity = <T,>(x: T): T => x;

const Ui = { Card: (p: { children?: React.ReactNode }) => <div className="card">{p.children}</div> };
export default Ui;
