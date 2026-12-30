import { useEffect, useRef, useState, type ChangeEvent, type SyntheticEvent } from 'react'
import { ApiError } from '@/api/client'

type Errors = Record<string, string | undefined>
type TextKeys<T> = { [K in keyof T]: T[K] extends string ? K : never }[keyof T] & string

interface Config<T> {
  initial: T
  /** Checks that need no server. Return a message per field; undefined means fine. */
  validate?: (values: T) => Errors
  /** Throws ApiError on failure: field errors land on the fields, the rest in `formError`. */
  onSubmit: (values: T) => Promise<unknown>
  /** Error codes without a field list that belong to a field, e.g. `{ name_taken: 'name' }`. */
  codeFields?: Record<string, string>
}

/**
 * State of one form. Spread `form.input('host')` on text controls, use `form.set` for the rest,
 * `form.error('host')` on the Field, and put `form.formProps` on the <form>.
 */
export function useForm<T extends object>({ initial, validate, onSubmit, codeFields }: Config<T>) {
  const [values, setValues] = useState(initial)
  const [errors, setErrors] = useState<Errors>({})
  const [formError, setFormError] = useState<string>()
  const [pending, setPending] = useState(false)
  const [failures, setFailures] = useState(0)
  const [dirty, setDirty] = useState(false)
  const ref = useRef<HTMLFormElement>(null)

  useEffect(() => {
    // After a refused submit, take people to the first field that needs attention.
    if (failures) ref.current?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus()
  }, [failures])

  const set = <K extends keyof T & string>(name: K, value: T[K]) => {
    setValues((current) => ({ ...current, [name]: value }))
    setErrors((current) => (current[name] ? { ...current, [name]: undefined } : current))
    setDirty(true)
  }

  /** Changes several values at once. */
  const merge = (patch: Partial<T>) => {
    setValues((current) => ({ ...current, ...patch }))
    setErrors((current) => ({ ...current, ...Object.fromEntries(Object.keys(patch).map((key) => [key, undefined])) }))
    setDirty(true)
  }

  const fail = (found: Errors, message?: string) => {
    setErrors(found)
    setFormError(message)
    setFailures((count) => count + 1)
  }

  const handleError = (error: unknown) => {
    if (!(error instanceof ApiError)) {
      fail({}, error instanceof Error ? error.message : String(error))
      return
    }
    if (error.code === 'confirmation_cancelled') return
    const found: Errors = {}
    const rest: string[] = []
    for (const { field, message } of error.fields) {
      const name = field.split('.')[0] ?? ''
      if (name in values) found[name] ??= message
      else rest.push(message)
    }
    const known = codeFields?.[error.code]
    if (known) found[known] = error.message
    fail(found, Object.keys(found).length && !rest.length ? undefined : (rest[0] ?? error.message))
  }

  const submit = async (event?: SyntheticEvent) => {
    event?.preventDefault()
    event?.stopPropagation()
    if (pending) return
    const found = validate?.(values) ?? {}
    if (Object.values(found).some(Boolean)) {
      fail(found)
      return
    }
    setErrors({})
    setFormError(undefined)
    setPending(true)
    await onSubmit(values).catch(handleError)
    setPending(false)
  }

  return {
    values,
    set,
    merge,
    dirty,
    pending,
    formError,
    error: (name: keyof T & string) => errors[name],
    input: (name: TextKeys<T>) => ({
      name,
      value: values[name] as string,
      onChange: (event: ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) =>
        set(name, event.target.value as T[typeof name]),
    }),
    submit,
    formProps: { ref, noValidate: true, onSubmit: (event: SyntheticEvent) => void submit(event) },
  }
}
