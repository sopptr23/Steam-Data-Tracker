// Small building blocks that match the Simple Design System pieces in the Figma file:
// Button, Tag, InputField, SearchBox, Card, and the "‹  Groups" back link.
import type { AnchorHTMLAttributes, ButtonHTMLAttributes, ReactNode } from "react";
import { Link } from "react-router-dom";

type Variant = "primary" | "neutral" | "subtle";
type Size = "medium" | "small";

function buttonClass(variant: Variant, size: Size, full?: boolean, extra?: string): string {
  return ["button", `button-${variant}`, size === "small" && "button-small", full && "button-full", extra]
    .filter(Boolean)
    .join(" ");
}

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: Size;
  full?: boolean;
}

export function Button({ variant = "neutral", size = "medium", full, className, ...rest }: ButtonProps) {
  return <button type="button" className={buttonClass(variant, size, full, className)} {...rest} />;
}

interface ButtonLinkProps extends AnchorHTMLAttributes<HTMLAnchorElement> {
  variant?: Variant;
  to?: string;
}

// Looks like a button but goes somewhere: an app page (`to`) or a file download (`href`).
export function ButtonLink({ variant = "neutral", to, href, className, ...rest }: ButtonLinkProps) {
  const classes = buttonClass(variant, "medium", false, className);
  if (to) return <Link to={to} className={classes} {...rest} />;
  return <a href={href} className={classes} {...rest} />;
}

export function Tag({ children }: { children: ReactNode }) {
  return <span className="tag">{children}</span>;
}

export function Tags({ labels }: { labels: string[] }) {
  return (
    <div className="tags">
      {labels.map((label) => (
        <Tag key={label}>{label}</Tag>
      ))}
    </div>
  );
}

interface InputFieldProps {
  label: string;
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
}

export function InputField({ label, value, onChange, placeholder }: InputFieldProps) {
  return (
    <label className="field">
      <span>{label}</span>
      <input
        className="input"
        value={value}
        placeholder={placeholder}
        maxLength={80}
        onChange={(event) => onChange(event.target.value)}
      />
    </label>
  );
}

const closeIcon = (
  <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
    <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
  </svg>
);

interface SearchBoxProps {
  value: string;
  onChange: (value: string) => void;
  placeholder?: string;
  label: string;
}

export function SearchBox({ value, onChange, placeholder, label }: SearchBoxProps) {
  return (
    <div className="search">
      <input
        type="search"
        aria-label={label}
        value={value}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
      />
      {value && (
        <button type="button" className="icon-button" aria-label="Clear search" onClick={() => onChange("")}>
          {closeIcon}
        </button>
      )}
    </div>
  );
}

interface CardProps {
  children: ReactNode;
  gap?: 100 | 300 | 400;
  className?: string;
}

export function Card({ children, gap, className }: CardProps) {
  const classes = ["card", gap && `card-gap-${gap}`, className].filter(Boolean).join(" ");
  return <section className={classes}>{children}</section>;
}

// A card's bold title with a gray line under it.
export function CardHead({ title, subtitle }: { title: string; subtitle: string }) {
  return (
    <div className="card-head">
      <h2 className="body-strong">{title}</h2>
      <p className="small muted">{subtitle}</p>
    </div>
  );
}

export function BackLink() {
  return (
    <Link to="/" className="back-link">
      {"‹  Groups"}
    </Link>
  );
}

export function ErrorBox({ message }: { message: string }) {
  return (
    <p className="error" role="alert">
      {message}
    </p>
  );
}
