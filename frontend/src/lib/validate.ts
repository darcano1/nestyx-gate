import type { TFunction } from 'i18next'

/** The same rules as the backend, with sentences instead of regular expressions. */
export const validators = (t: TFunction) => ({
  required: (value: string) => (value.trim() ? undefined : t('validation.required')),
  number: (value: string, min: number, max: number) =>
    /^\d+$/.test(value.trim()) && Number(value) >= min && Number(value) <= max
      ? undefined
      : t('validation.number', { min, max }),
  alias: (value: string) =>
    /^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$/.test(value) ? undefined : t('validation.alias'),
  environment: (value: string) =>
    /^[a-z0-9][a-z0-9-]{0,30}$/.test(value) ? undefined : t('validation.environment'),
  username: (value: string) =>
    /^[A-Za-z0-9][A-Za-z0-9._-]{1,39}$/.test(value) ? undefined : t('validation.username'),
  tags: (value: string[]) =>
    value.every((tag) => /^[A-Za-z0-9][A-Za-z0-9._:-]{0,40}$/.test(tag)) ? undefined : t('validation.tags'),
  path: (value: string) =>
    value.trim().startsWith('/') && !value.split('/').includes('..') ? undefined : t('validation.path'),
  password: (value: string) => (value.length >= 12 ? undefined : t('validation.password', { min: 12 })),
})

/** A textarea with one entry per line. */
export const lines = (text: string) =>
  text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
