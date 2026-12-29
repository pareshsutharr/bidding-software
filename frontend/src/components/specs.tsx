import type { Spec } from "@/lib/types";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";

/** "Width: 450 mm" on each line. Throws in plain words if a line is not written that way. */
export function readSpecs(text: string): Spec[] {
  return text.split("\n").filter((l) => l.trim()).map((line) => {
    const at = line.indexOf(":");
    const name = line.slice(0, at).trim();
    const value = line.slice(at + 1).trim();
    if (at < 1 || !name || !value) throw new Error(`Write "${line.trim()}" as Name: value`);
    return { name, value };
  });
}

export function SpecsField({ specs, hint }: { specs: Spec[]; hint: string }) {
  return (
    <div className="space-y-1">
      <Label htmlFor="specs">Specifications</Label>
      <Textarea id="specs" name="specs" rows={6} defaultValue={specs.map((s) => `${s.name}: ${s.value}`).join("\n")} placeholder={"Width: 450 mm\nWarranty: 3 years"} />
      <p className="text-xs text-muted-foreground">{hint}</p>
    </div>
  );
}

export function SpecList({ specs }: { specs: Spec[] }) {
  if (!specs.length) return <p className="text-xs text-muted-foreground">No specifications entered.</p>;
  return <p className="text-xs break-words text-muted-foreground">{specs.map((s) => `${s.name}: ${s.value}`).join(" · ")}</p>;
}
