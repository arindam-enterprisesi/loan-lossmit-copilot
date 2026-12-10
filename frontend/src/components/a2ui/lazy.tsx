"use client";

import dynamic from "next/dynamic";

// The two drawing libraries are large and only some answers use them, so they are fetched when a card first needs one.
const Loading = () => <div className="h-40 animate-pulse rounded-lg bg-panel" aria-hidden />;

export const BarChartView = dynamic(() => import("./charts").then((m) => m.BarChartView), { ssr: false, loading: Loading });
export const DonutChartView = dynamic(() => import("./charts").then((m) => m.DonutChartView), { ssr: false, loading: Loading });
export const FlowchartView = dynamic(() => import("./flow").then((m) => m.FlowchartView), { ssr: false, loading: Loading });
