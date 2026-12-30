import { useMutation, useQueryClient } from '@tanstack/react-query'
import { invalidate, type Resource } from '@/api/queries'
import { toast } from '@/components/ui/toast'

/**
 * A button that changes something: runs, reports the result as a toast and reloads what it touched.
 * `run` rejects on failure, so a ConfirmDialog stays open; `start` is for plain onClick handlers.
 */
export function useAction<Input, Output>({
  action,
  success,
  refresh = [],
  onDone,
}: {
  action: (input: Input) => Promise<Output>
  success?: string | ((output: Output, input: Input) => string | undefined)
  refresh?: Resource[]
  /** Runs before the reload. Return `navigate(...)` after deleting, so the page of the deleted item is gone by then. */
  onDone?: (output: Output) => unknown
}) {
  const client = useQueryClient()
  const mutation = useMutation({
    mutationFn: action,
    onSuccess: async (output, input) => {
      const text = typeof success === 'function' ? success(output, input) : success
      if (text) toast.success(text)
      await onDone?.(output)
      void invalidate(client, ...refresh)
    },
    onError: (error) => toast.error(error),
  })
  return {
    run: mutation.mutateAsync,
    start: mutation.mutate,
    pending: mutation.isPending,
    /** The input of the running call, to mark the right row as busy. */
    input: mutation.isPending ? mutation.variables : undefined,
  }
}
