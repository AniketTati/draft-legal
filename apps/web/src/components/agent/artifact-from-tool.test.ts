/**
 * The playbook_check artifact renderer, against the response shape the API
 * actually sends.
 *
 * Phase 0 changed that shape: `passed` went from a COUNT of passing rules to a
 * boolean verdict, the counts moved to passedCount/failedCount, and the API
 * gained `summary` and `uncovered`. Typechecking the renderer proves nothing
 * here — `Number(someBoolean)` compiles perfectly and renders "1 passed" for
 * every clause in the document.
 *
 * These fixtures are copied from real `playbook_check` responses.
 */
import { describe, it, expect } from 'vitest'
import { artifactFromToolResult } from './artifact-from-tool'

/** Post-Phase-0 response: verdict booleans, explicit counts, summary, uncovered. */
const CURRENT = {
  name: 'playbook_check',
  result: {
    contract: { id: 'c1', title: 'Vendor MSA', type: 'MSA', totalClauses: 43 },
    summary: {
      // checkedClauses always equals checks.length — buildSummary derives it
      // from the same array. Keep the fixture consistent with what the API
      // can actually emit, or the test asserts against a response that does
      // not exist.
      worstSeverity: 'critical', deviationCount: 1, checkedClauses: 2,
      coveredClauses: 2, uncoveredClauses: 41, totalClauses: 43,
      truncated: false, requiresHumanGate: true,
    },
    checks: [
      {
        clauseId: 'cl1', clauseType: 'limitation_of_liability', sectionRef: '5.2',
        riskRating: 'unfavorable', worstSeverity: 'critical',
        category: { id: 'cat1', name: 'Limitation of Liability' },
        violations: [{ passed: false, severity: 'critical' }, { passed: true, severity: 'low' }],
        passed: false, passedCount: 1, failedCount: 1, failed: 1,
      },
      {
        clauseId: 'cl2', clauseType: 'governing_law', sectionRef: '12.1',
        riskRating: 'neutral', worstSeverity: null,
        category: { id: 'cat2', name: 'Governing Law' },
        violations: [{ passed: true, severity: 'high' }, { passed: true, severity: 'high' }],
        passed: true, passedCount: 2, failedCount: 0, failed: 0,
      },
    ],
    uncovered: [
      { clauseId: 'cl3', clauseType: 'confidentiality', sectionRef: '8.1', reason: 'positions_have_no_rules' },
    ],
    unmapped: ['exotic_clause'],
  },
}

describe('playbook_check artifact', () => {
  it('renders rule tallies from the counts, not from the verdict', () => {
    const a = artifactFromToolResult(CURRENT) as { rows: Array<Record<string, string>> }
    expect(a).toBeTruthy()
    // Reading `passed` as a number here would print "1 passed" for the first
    // row (Number(false) === 0 → "0 passed") and "1 passed" for the second.
    expect(a.rows[0].violations).toBe('1 failed / 1 passed')
    expect(a.rows[1].violations).toBe('0 failed / 2 passed')
  })

  it('reports how much of the document was actually examined', () => {
    const a = artifactFromToolResult(CURRENT) as { subtitle: string }
    // "3 clauses checked" alone was the misleading half — it read as full
    // coverage of a 43-clause contract.
    expect(a.subtitle).toContain('2 of 43 clauses checked')
    expect(a.subtitle).toContain('1 not covered by the playbook')
    expect(a.subtitle).toContain('1 unmapped clause type')
  })

  it('says so when results were truncated', () => {
    const truncated = {
      ...CURRENT,
      result: { ...CURRENT.result, summary: { ...CURRENT.result.summary, truncated: true } },
    }
    const a = artifactFromToolResult(truncated) as { subtitle: string }
    expect(a.subtitle).toContain('results truncated')
  })

  it('carries the worst severity per clause', () => {
    const a = artifactFromToolResult(CURRENT) as { rows: Array<Record<string, string>> }
    expect(a.rows[0].worstSeverity).toBe('critical')
    expect(a.rows[1].worstSeverity).toBe('—')
  })

  it('still renders a pre-Phase-0 payload without crashing', () => {
    // An agent turn can replay a tool result recorded before the API changed,
    // and a stale browser tab can receive one from a rolling deploy. Degrading
    // is fine; throwing is not.
    const legacy = {
      name: 'playbook_check',
      result: {
        contract: { id: 'c1', title: 'Old', type: 'NDA', totalClauses: 2 },
        checks: [{
          clauseType: 'limitation_of_liability', sectionRef: '5.2',
          riskRating: 'unfavorable', worstSeverity: 'high',
          category: { id: 'cat1', name: 'Limitation of Liability' },
          violations: [{ passed: false, severity: 'high' }],
          passed: 0, failed: 1,          // the old numeric semantics
        }],
        unmapped: [],
      },
    }
    const a = artifactFromToolResult(legacy) as { rows: Array<Record<string, string>>; subtitle: string }
    expect(a).toBeTruthy()
    expect(a.rows[0].violations).toBe('1 failed / 0 passed')
    expect(a.subtitle).toContain('clauses checked')
  })

  it('returns null when there is nothing to show', () => {
    expect(artifactFromToolResult({ name: 'playbook_check', result: { checks: [] } })).toBeNull()
  })
})

describe('approval_list artifact', () => {
  // Copied from a live approval_list result. The API nests the contract and
  // the instance; the table columns read flat keys.
  const LIVE = {
    name: 'approval_list',
    result: {
      items: [
        {
          stepId: 's1', stepName: 'Legal', status: 'PENDING',
          contract: {
            id: 'cmrqlnh2m0025nj3ntaw122yx',
            title: 'Salesforce.com – American Express Order Form — amendment',
            counterpartyName: 'salesforce.com, inc.',
            value: null, currency: 'USD',
          },
          instance: { submittedAt: '2026-07-19T15:44:57.256Z' },
        },
        {
          stepId: 's2', stepName: 'Legal', status: 'PENDING',
          contract: {
            id: 'cmrtgqer7000410a5rriz2v13',
            title: 'Blue Cube & ABC Corporation Master Services Agreement',
            counterpartyName: 'Blue Cube, Inc.',
            value: '100000', currency: 'USD',
          },
          instance: { submittedAt: '2026-07-20T16:55:14.002Z' },
        },
      ],
      total: 2,
      scope: 'my-queue',
    },
  }

  it('reads contract and instance fields out of the nested approval_list payload', () => {
    const a = artifactFromToolResult(LIVE) as {
      rows: Array<Record<string, unknown>>
      subtitle: string
      rowHref?: string
    }
    expect(a).toBeTruthy()
    expect(a.subtitle).toBe('2 awaiting your decision')
    expect(a.rows[0].contractTitle).toBe('Salesforce.com – American Express Order Form — amendment')
    expect(a.rows[0].counterpartyName).toBe('salesforce.com, inc.')
    expect(a.rows[0].submittedAt).toBe('2026-07-19T15:44:57.256Z')
    expect(a.rows[1].contractTitle).toBe('Blue Cube & ABC Corporation Master Services Agreement')
    expect(a.rows[1].counterpartyName).toBe('Blue Cube, Inc.')
    expect(a.rows[1].value).toBe(100000)
    expect(a.rows[1].id).toBe('cmrtgqer7000410a5rriz2v13')
    expect(a.rowHref).toBe('/contracts/:id')
  })

  it('still renders a flat payload', () => {
    const a = artifactFromToolResult({
      name: 'approval_list',
      result: {
        items: [{
          contractId: 'c1', contractTitle: 'Old MSA', counterpartyName: 'Acme',
          value: 25000, submittedAt: '2026-01-02T00:00:00Z',
        }],
      },
    }) as { rows: Array<Record<string, unknown>> }
    expect(a.rows[0].contractTitle).toBe('Old MSA')
    expect(a.rows[0].value).toBe(25000)
    expect(a.rows[0].id).toBe('c1')
  })
})

describe('search results', () => {
  it('V2 follow-up — lists each contract once, and says when the list is partial', () => {
    const hit = (contractId: string, sectionRef: string) => ({ contractId, contractTitle: `Contract ${contractId}`, sectionRef, excerpt: 'Limitation of Liability…' })
    const a = artifactFromToolResult({
      name: 'portfolio_search',
      result: {
        query: 'limitation of liability',
        hits: [hit('a', '8'), hit('b', '12'), hit('a', '8.2'), hit('c', '9'), hit('a', '14')],
        total: 5,
        coverage: { returned: 3, totalMatching: 104, complete: false, note: 'Showing the 3 most relevant contracts; 104 match.' },
      },
    } as never)
    expect(a).toMatchObject({ kind: 'table', subtitle: '3 of 104 matching contracts' })
    expect((a as unknown as { rows: Array<{ id: string }> }).rows.map(r => r.id)).toEqual(['a', 'b', 'c'])
  })

  it('a complete list just counts its contracts', () => {
    const a = artifactFromToolResult({
      name: 'contract_search',
      result: { results: [{ id: 'x', title: 'X' }, { id: 'y', title: 'Y' }], total: 2, coverage: { returned: 2, totalMatching: 2, complete: true } },
    } as never)
    expect(a).toMatchObject({ subtitle: '2 matching contracts' })
  })
})
