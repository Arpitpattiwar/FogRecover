export const number = new Intl.NumberFormat("en-IN");
export const money = new Intl.NumberFormat("en-IN", {
  style: "currency", currency: "INR", maximumFractionDigits: 0,
});
export const time = new Intl.DateTimeFormat("en-GB", {
  hour: "2-digit", minute: "2-digit", timeZone: "Asia/Kolkata",
});
export const dateTime = new Intl.DateTimeFormat("en-GB", {
  day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
  timeZone: "Asia/Kolkata",
});

export function schedule(departure: string, arrival: string) {
  const start = new Date(departure);
  const end = new Date(arrival);
  const localDate = (value: Date) => value.toLocaleDateString("en-GB", { timeZone: "Asia/Kolkata" });
  const display = localDate(start) === localDate(end) ? time : dateTime;
  return `${display.format(start)} – ${display.format(end)}`;
}
