/**
 * `@evokai/evokai-ui/components`: import it once and every component of an answer is drawn from the page's own bundle,
 * with no later download. For a page delivered as one file, or one whose rules allow no script but its own.
 *
 *   import '@evokai/evokai-ui/components'
 */
import business from './business'
import comparisons from './comparisons'
import data from './data'
import forms from './forms'
import { addDrawings, type Drawings } from './index'
import media from './media'
import numbers from './numbers'
import people from './people'
import structure from './structure'
import { installStyles } from './styles'
import time from './time'

/** Every drawing by component name. Importing this file already makes them available. */
export const drawings: Drawings = { ...structure, ...data, ...forms, ...media, ...numbers, ...comparisons, ...time, ...business, ...people }

addDrawings(drawings, installStyles)
