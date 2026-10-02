import { Tabs as Primitive } from 'radix-ui'
import { cn } from 'cn'
import type { ComponentProps } from 'react'

export const Tabs = Primitive.Root
export function TabsList({
  className,
  ...props
}: ComponentProps<typeof Primitive.List>) {
  return (
    <Primitive.List
      className={cn(
        'flex max-w-full gap-1 overflow-x-auto px-1 border-b pb-2',
        className,
      )}
      {...props}
    />
  )
}
export function TabsTrigger({
  className,
  ...props
}: ComponentProps<typeof Primitive.Trigger>) {
  return (
    <Primitive.Trigger
      className={cn(
        'shrink-0 rounded-md px-3 py-2 text-muted-foreground data-[state=active]:bg-secondary data-[state=active]:text-foreground',
        className,
      )}
      {...props}
    />
  )
}
export const TabsContent = Primitive.Content
