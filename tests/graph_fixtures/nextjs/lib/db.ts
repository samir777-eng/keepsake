"use server";

export async function listItems() {
  return [];
}

export async function getItem(id: string) {
  const all = await listItems();
  return all.find((x: { id: string }) => x.id === id);
}
