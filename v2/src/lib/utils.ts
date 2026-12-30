/**
 * Utility: combine class names with clsx + tailwind-merge.
 * shadcn convention.
 */
import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}
