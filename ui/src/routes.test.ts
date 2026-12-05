import { describe, expect, it } from 'vitest'

import { normalize, route } from './routes'

describe('route', () => {
  it.each([
    ['/', { page: 'dashboard' }],
    ['/sources', { page: 'sources' }],
    ['/articles', { page: 'articles' }],
    ['/articles/42', { page: 'article', id: 42 }],
    ['/review', { page: 'review' }],
    ['/workflow-runs/31', { page: 'workflow-run', id: 31 }],
    ['/workflow-runs/x', { page: 'not-found' }],
    ['/library', { page: 'library' }],
    ['/library/workflows/article-coverage', { page: 'definition', kind: 'workflow', slug: 'article-coverage', version: null }],
    ['/library/skills/judge-coverage/versions/2', { page: 'definition', kind: 'skill', slug: 'judge-coverage', version: 2 }],
    ['/library/workflows/article-coverage/edit', { page: 'definition-edit', kind: 'workflow', slug: 'article-coverage' }],
    ['/library/new/skill', { page: 'definition-new', kind: 'skill' }],
    ['/library/assistant', { page: 'assistant' }],
    ['/library/workflows/new', { page: 'definition', kind: 'workflow', slug: 'new', version: null }],
    ['/library/workflows/Bad_Slug', { page: 'not-found' }],
    ['/library/things/x', { page: 'not-found' }],
    ['/articles/abc', { page: 'not-found' }],
    ['/articlesX', { page: 'not-found' }],
    ['/nope', { page: 'not-found' }],
  ])('maps %s', (path, expected) => {
    expect(route(path)).toEqual(expected)
  })
})

describe('normalize', () => {
  it('drops trailing slashes except on the root', () => {
    expect(normalize('/articles/5/')).toBe('/articles/5')
    expect(normalize('/')).toBe('/')
  })
})
