import { Leaf, Package, Recycle, Shirt, Trash2, Truck, type LucideIcon } from "lucide-react";
import type { WasteIcon } from "./api";

export const wasteIconOptions: { value: WasteIcon; label: string }[] = [
  { value: "Trash2", label: "Mülltonne" },
  { value: "Package", label: "Paket" },
  { value: "Leaf", label: "Blatt" },
  { value: "Recycle", label: "Recycling" },
  { value: "Truck", label: "Abholfahrzeug" },
  { value: "Shirt", label: "Textilien" },
];

export const wasteIcons: Record<WasteIcon, LucideIcon> = {
  Trash2, Package, Leaf, Recycle, Truck, Shirt,
};

export function defaultWasteStyle(title: string): { icon: WasteIcon; color: string } {
  if (/papier|pappe|karton/i.test(title)) return { icon: "Package", color: "paper" };
  if (/bio|grün|gruen|garten/i.test(title)) return { icon: "Leaf", color: "bio" };
  if (/gelb|wertstoff|verpackung|kunststoff/i.test(title)) return { icon: "Recycle", color: "recycling" };
  if (/glas/i.test(title)) return { icon: "Recycle", color: "glass" };
  return { icon: "Trash2", color: "residual" };
}
