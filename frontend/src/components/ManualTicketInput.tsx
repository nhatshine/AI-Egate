export interface ManualTicketInputProps {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  canSubmit: boolean;
  busy?: boolean;
  disabled?: boolean;
}

export default function ManualTicketInput({ value, onChange, onSubmit, canSubmit, busy = false, disabled = false }: ManualTicketInputProps) {
  const id = useId();
  const blocked = disabled || busy || !canSubmit || !value.trim();
  return <form className="manual-ticket-form" aria-label="Nhập mã vé thủ công" onSubmit={(event) => {
    event.preventDefault();
    if (!blocked) onSubmit();
  }}>
    <div className="manual-ticket-field">
      <label htmlFor={id}>Mã vé</label>
      <input id={id} name="ticket_code" type="text" value={value} required autoComplete="off" spellCheck={false}
        autoCapitalize="characters" disabled={disabled || busy} aria-describedby={`${id}-help`}
        onChange={(event) => onChange(event.target.value)} placeholder="Nhập mã trên vé" />
      <p id={`${id}-help`}>Nhập mã vé thay cho quét QR. Nhấn Enter hoặc chọn Kiểm tra vé.</p>
    </div>
    <KioskButton type="submit" disabled={blocked} loading={busy} loadingLabel="Đang kiểm tra vé…">Kiểm tra vé</KioskButton>
  </form>;
}
import { useId } from 'react';
import KioskButton from './KioskButton.tsx';
