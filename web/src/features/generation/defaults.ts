// Keep the initial choices aligned with the production catalog. Saved choices win.
export const defaultVideoModel = "Dreamina Seedance 2.6 flash";
export const defaultTextModel = "gpt-6.3-astra";
export const imageRatios = ["1:1", "5:4", "4:5", "4:3", "3:4", "3:2", "2:3", "16:9", "9:16", "21:9"]
  .map(value => ({ value, label: value }));
export const imageTiers = ["auto", "1K", "2K", "4K"];
export function imageSizeOptions(autoLabel: string, legacy: Record<string, string>) {
  return [
    ...imageTiers.map(value => ({ value, label: value === "auto" ? autoLabel : value })),
    ...Object.entries(legacy).map(([value, label]) => ({ value, label })),
  ];
}
