import { FileUp } from 'lucide-react'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { cn } from '@/lib/cn'
import { Button } from './button'
import type { ControlProps } from './field'
import { Textarea } from './input'

export interface TextFile {
  name: string
  text: string
}

/** Text that comes from a file or the clipboard: drop, choose or paste. Files are read locally. */
export function FileText({
  value,
  onChange,
  onFiles,
  accept,
  multiple,
  placeholder,
  rows = 7,
  ...props
}: ControlProps & {
  value: string
  onChange: (value: string) => void
  onFiles: (files: TextFile[]) => void
  accept?: string
  multiple?: boolean
  placeholder: string
  rows?: number
}) {
  const { t } = useTranslation()
  const [over, setOver] = useState(false)
  const picker = useRef<HTMLInputElement>(null)
  const read = async (list: FileList | null) => {
    const files = Array.from(list ?? []).slice(0, multiple ? 11 : 1)
    onFiles(await Promise.all(files.map(async (file) => ({ name: file.name, text: await file.text() }))))
  }
  return (
    <div
      onDragOver={(event) => {
        event.preventDefault()
        setOver(true)
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(event) => {
        event.preventDefault()
        setOver(false)
        void read(event.dataTransfer.files)
      }}
    >
      <Textarea
        {...props}
        mono
        rows={rows}
        autoCapitalize="none"
        value={value}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
        className={cn(over && 'outline-2 outline-offset-2 outline-accent outline-dashed')}
      />
      <input
        ref={picker}
        type="file"
        hidden
        accept={accept}
        multiple={multiple}
        onChange={(event) => {
          void read(event.target.files).then(() => {
            if (picker.current) picker.current.value = '' // The same file can be chosen again.
          })
        }}
      />
      <Button className="mt-2" icon={<FileUp className="size-4" aria-hidden />} onClick={() => picker.current?.click()}>
        {t(multiple ? 'common.chooseFiles' : 'common.chooseFile')}
      </Button>
    </div>
  )
}
