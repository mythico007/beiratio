import { Phone, Smartphone } from "lucide-react";
import { parsePhoneNumberFromString } from "libphonenumber-js";

export function phoneLink(value: unknown) {
  return `tel:${String(value).replace(/[^\d+*#,;]/g, "")}`;
}

export function formatPhoneNumber(value: string) {
  const trimmed = value.trim();
  if (!/^(?:\+|0)/.test(trimmed)) return value;
  const phone = parsePhoneNumberFromString(trimmed, { defaultCountry: "DE", extract: false });
  return phone?.isValid() ? phone.formatInternational() : value;
}

export function PhoneNumber({ value, mobile = false, label, person }: {
  value: string; mobile?: boolean; label?: string; person?: string;
}) {
  const Icon = mobile ? Smartphone : Phone;
  const title = label ?? (mobile ? "Mobiltelefon" : "Telefonnummer");
  return <a className="contact-phone" href={phoneLink(value)}>
    <Icon size={15} aria-label={title} role="img"><title>{title}</title></Icon>
    <span>{formatPhoneNumber(value)}{person ? ` · ${person}` : ""}</span>
  </a>;
}
