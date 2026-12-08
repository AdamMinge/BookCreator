import { describe, expect, it } from 'vitest'
import { attentionCount, countRuns, durationOf, endNotice, firstFilter, formatDuration, formatTime, groupOf, openHref, readOpen, runTone, runWord, unclearNote, waitNote, writeOpen } from './activity'
import type { JobRun } from './types'

const run = (over: Partial<JobRun>): JobRun => ({ run_id: 'r', label: 'L', state: 'running', done: 0, total: 1, current: null, error: null, ...over })

describe('activity helpers', () => {
  it('says what a live run waits for: whatever holds the graphics card, whatever the run is', () => {
    expect(waitNote(run({ kind: 'images', progress: { waiting: 'story' } }))).toBe('Waiting for the story to finish')
    expect(waitNote(run({ kind: 'text', progress: { waiting: 'pictures' } }))).toBe('Waiting for the pictures to finish')
    // another book's pictures, or another book's story
    expect(waitNote(run({ kind: 'images', progress: { waiting: 'pictures' } }))).toBe('Waiting for the pictures to finish')
    expect(waitNote(run({ kind: 'text', progress: { waiting: 'story' } }))).toBe('Waiting for the story to finish')
    expect(waitNote(run({ kind: 'images', progress: null }))).toBeNull()
    expect(waitNote(run({ kind: 'images', state: 'cancelled', progress: { waiting: 'story' } }))).toBeNull()
  })

  it('writes durations in whole units', () => {
    expect(formatDuration(40_000)).toBe('40 s')
    expect(formatDuration(0)).toBe('0 s')
    expect(formatDuration(59_999)).toBe('59 s')
    expect(formatDuration(60_000)).toBe('1 min')
    expect(formatDuration(4 * 60_000 + 30_000)).toBe('4 min')
    expect(formatDuration(59 * 60_000)).toBe('59 min')
    expect(formatDuration(65 * 60_000)).toBe('1 h 5 min')
    expect(formatDuration(120 * 60_000)).toBe('2 h')
    expect(formatDuration(-5)).toBe('0 s')
  })

  it('writes the local time as HH:MM, and nothing for no time', () => {
    expect(formatTime(new Date(2026, 11, 7, 9, 5).toISOString())).toBe('09:05')
    expect(formatTime(new Date(2026, 11, 7, 23, 41).toISOString())).toBe('23:41')
    expect(formatTime(null)).toBe('')
    expect(formatTime('nonsense')).toBe('')
  })

  it('counts a run in one group, and only what needs the author counts as attention', () => {
    const runs = [
      run({ run_id: 'a', state: 'running' }),
      run({ run_id: 'b', state: 'paused' }),
      run({ run_id: 'c', state: 'failed' }),
      run({ run_id: 'd', state: 'complete', unknown: 2 }),
      run({ run_id: 'e', state: 'complete' }),
      run({ run_id: 'f', state: 'cancelled' }),
    ]
    expect(runs.map(groupOf)).toEqual(['running', 'running', 'needs', 'needs', 'finished', 'finished'])
    expect(countRuns(runs)).toEqual({ running: 2, needs: 2, finished: 2, all: 6 })
    expect(attentionCount(runs)).toBe(4)
    expect(firstFilter(runs)).toBe('running')
    expect(firstFilter(runs.slice(2))).toBe('needs')
    expect(firstFilter(runs.slice(4))).toBe('all')
  })

  it('times a run from its start to its end, or to now while it goes on', () => {
    const start = new Date(2026, 11, 7, 9, 0, 0)
    const at = (s: number) => new Date(start.getTime() + s * 1000).toISOString()
    expect(durationOf(run({ created_at: at(0), ended_at: at(65 * 60) }), 0)).toBe('1 h 5 min')
    expect(durationOf(run({ created_at: at(0), state: 'running' }), start.getTime() + 40_000)).toBe('40 s')
    expect(durationOf(run({ created_at: at(0), state: 'complete', ended_at: null }), Date.now())).toBeNull() // an old log
    expect(durationOf(run({}), 0)).toBeNull()
  })

  it('links an item to its picture, or to the card of its character or place', () => {
    expect(openHref('b', { step: 'illustrations', id: 'ill-2' })).toBe('#/book/b/illustrations?focus=illustration%2Fill-2')
    expect(openHref('b', { step: 'characters', id: 'max' })).toBe('#/book/b/characters?focus=character%2Fmax')
    expect(openHref('b', { step: 'places', id: 'garden' })).toBe('#/book/b/places?focus=place%2Fgarden')
  })

  it('has a sentence for each way a run ends, and none for one that goes on', () => {
    expect(endNotice(run({ state: 'complete', label: 'Pictures' }))).toBe('Pictures finished')
    expect(endNotice(run({ state: 'running' }))).toBeNull()
  })

  it('keeps the open state, and survives a refusing storage', () => {
    window.localStorage.clear()
    expect(readOpen()).toBe(false)
    writeOpen(true)
    expect(window.localStorage.getItem('bookcreator.activity.open')).toBe('true')
    expect(readOpen()).toBe(true)
  })

  it('calls a run by one word, wherever it is shown: items that may not have been made need review', () => {
    expect(runWord(run({ state: 'running' }))).toBe('Running')
    expect(runWord(run({ state: 'complete' }))).toBe('Finished')
    expect(runWord(run({ state: 'complete', unknown: 2 }))).toBe('Needs your review')
    expect(runWord(run({ state: 'cancelled', unknown: 1 }))).toBe('Needs your review')
    expect(runWord(run({ state: 'unknown' }))).toBe('Needs your review')
    expect(runWord(run({ state: 'running', unknown: 1 }))).toBe('Running') // not over: nothing to decide yet
    expect(runWord(run({ state: 'failed' }))).toBe('Failed')
  })

  it('tones a run: attention for what the author must look at, done for what finished well', () => {
    expect(runTone(run({ state: 'failed' }))).toBe('attention')
    expect(runTone(run({ state: 'unknown' }))).toBe('attention')
    expect(runTone(run({ state: 'cancelled', unknown: 1 }))).toBe('attention')
    expect(runTone(run({ state: 'complete' }))).toBe('done')
    expect(runTone(run({ state: 'running' }))).toBe('')
  })

  it('warns that trying again may make some twice, with the number that may not have been made', () => {
    expect(unclearNote(run({ state: 'complete', unknown: 3 }))).toBe('3 may or may not have been made. Trying again may make some of them twice.')
  })
})
