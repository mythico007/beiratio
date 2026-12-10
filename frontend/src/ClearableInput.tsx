import { useRef, type InputHTMLAttributes } from "react";
import { X } from "lucide-react";

type Props = Omit<InputHTMLAttributes<HTMLInputElement>, "value" | "onChange"> & {
  value: string;
  onValueChange: (value: string) => void;
  clearLabel?: string;
};

export function ClearableInput({ value, onValueChange, clearLabel = "Eingabe löschen", ...props }: Props) {
  const input = useRef<HTMLInputElement>(null);
  return <span className="clearable-input">
    <input {...props} ref={input} value={value} onChange={(event) => onValueChange(event.target.value)} />
    {value && <button type="button" className="clear-input-button" aria-label={clearLabel} title={clearLabel}
      disabled={props.disabled || props.readOnly} onClick={(event) => {
        event.preventDefault();
        onValueChange("");
        input.current?.focus();
      }}><X size={16} aria-hidden="true" /></button>}
  </span>;
}
