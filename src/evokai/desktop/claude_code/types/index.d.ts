/** Turns that ended while a message waited for the person's choice: its marks are asked again. */
export type Turns = number

declare module 'claude-code' {
  interface PluginState {
    evokai: { turns: Turns }
  }
}
