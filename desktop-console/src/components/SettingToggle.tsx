export interface SettingToggleProps {
  label: string;
  detail: string;
  checked: boolean;
  disabled?: boolean;
  onChange: (checked: boolean) => void;
}

export function SettingToggle({ label, detail, checked, disabled = false, onChange }: SettingToggleProps) {
  return (
    <label className={`setting-toggle${disabled ? " disabled" : ""}`}>
      <span><b>{label}</b><small>{detail}</small></span>
      <input type="checkbox" checked={checked} disabled={disabled} onChange={(event) => onChange(event.target.checked)} />
      <i aria-hidden="true" />
    </label>
  );
}
