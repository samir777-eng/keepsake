import { getItem } from "@/lib/db";

export async function GET(req: Request, { params }: { params: { id: string } }) {
  return Response.json(await getItem(params.id));
}

export const POST = async (req: Request) => new Response(null, { status: 204 });
