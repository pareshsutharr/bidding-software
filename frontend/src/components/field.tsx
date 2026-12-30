import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

type Props = React.ComponentProps<typeof Input> & { name: string; label: string; hint?: React.ReactNode };

export function Field({ label, hint, ...props }: Props) {
  const id = props.id ?? props.name;
  return (
    <div className="space-y-1">
      <Label htmlFor={id}>{label}</Label>
      <Input {...props} id={id} />
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
    </div>
  );
}

/** Text from a form, or null when it was left empty. Money and quantities stay text. */
export const read = (form: FormData, name: string) => String(form.get(name) ?? "").replaceAll(",", "").trim() || null;
export const readText = (form: FormData, name: string) => String(form.get(name) ?? "").trim() || null;
/** Words separated by commas or lines. */
export const readList = (text: FormDataEntryValue | null) => String(text ?? "").split(/[,\n]/).map((v) => v.trim()).filter(Boolean);
/** For an input that takes money: only digits and up to two decimals. */
export const moneyInput = { inputMode: "decimal", pattern: "[0-9,]+([.][0-9]{1,2})?", title: "Numbers only, for example 1250.50", autoComplete: "off" } as const;
