import type { NextRequest } from "next/server";
import { registerHandler } from "@/lib/auth-handlers";

export const dynamic = "force-dynamic";

export const POST = (request: NextRequest) => registerHandler(request);
