import { Bar, BarChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { Metrics } from "./api";

export default function OutcomeChart({ optimized, greedy }: { optimized: Metrics; greedy: Metrics }) {
  const chart = [
    { name: "Optimized", Allocated: optimized.allocated_count, Waitlisted: optimized.waitlisted_count },
    { name: "Greedy", Allocated: greedy.allocated_count, Waitlisted: greedy.waitlisted_count },
  ];
  return (
    <ResponsiveContainer width="100%" height="100%" minWidth={0}>
      <BarChart data={chart} layout="vertical" accessibilityLayer={false} margin={{ left: 0, right: 12, top: 3, bottom: 0 }}>
        <XAxis type="number" allowDecimals={false} tickLine={false} axisLine={false} />
        <YAxis type="category" dataKey="name" width={76} tickLine={false} axisLine={false} />
        <Tooltip cursor={{ fill: "#f1f4fa" }} />
        <Bar dataKey="Allocated" stackId="outcome" fill="#2659d9" barSize={22} />
        <Bar dataKey="Waitlisted" stackId="outcome" fill="#a9bad7" barSize={22} />
      </BarChart>
    </ResponsiveContainer>
  );
}
