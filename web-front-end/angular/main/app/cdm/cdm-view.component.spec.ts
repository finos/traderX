import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActivatedRoute, convertToParamMap, provideRouter, RouterModule } from '@angular/router';
import { BehaviorSubject, of } from 'rxjs';
import { CdmViewComponent, stepFieldsFirst } from './cdm-view.component';
import {
    CdmFill,
    CdmLineageStep,
    CdmOrderLineage,
    CdmResult,
    CdmService,
    CdmTrade,
    CdmTradeLineage,
    CdmValidation
} from './cdm.service';

const ORDER_ID = 'ord-017-0001';
const VALID: CdmValidation = { status: 'VALID', messages: [] };
const ORDER_MEANING = 'Sent to the TraderX matching engine (the venue, execution facility)';
const FILL_MEANING = 'Executed on the TraderX matching engine (the venue, execution facility)';
const DIRECT_MEANING = 'Booked bilaterally between the TraderX subsidiary and the client from the trade ticket, with no venue';

function step(stepType: string, key: string, previous: string | null, extra: Partial<CdmLineageStep> = {}): CdmLineageStep {
    return {
        storeGlobalKey: key,
        cdmGlobalKey: key.substring(0, 8),
        previousStoreGlobalKey: previous,
        cdmType: 'cdm.event.workflow.WorkflowStep',
        validation: VALID,
        stepType,
        timestamp: '2026-10-29T10:00:00Z',
        object: { meta: { globalKey: key.substring(0, 8) } },
        ...extra
    };
}

function fill(fillNumber: number, tradeId: string, quantity: number, price: number, filledSoFar: number, label: string): CdmFill {
    return {
        fillNumber,
        label,
        tradeId,
        quantity,
        price,
        executedAt: `2026-10-29T10:00:0${fillNumber}Z`,
        filledSoFar,
        executionType: 'OnVenue',
        executionTypeMeaning: FILL_MEANING,
        proposed: step('fill-proposed', `f${fillNumber}p`, null),
        accepted: step('fill-accepted', `f${fillNumber}a`, `f${fillNumber}p`, {
            object: { businessEvent: { eventDate: '2026-10-29' }, meta: { globalKey: `f${fillNumber}a` } }
        }),
        tradeState: {
            cdmRef: `cdm:trade:${tradeId}`,
            storeGlobalKey: `t${fillNumber}`,
            cdmGlobalKey: `t${fillNumber}`,
            positionState: 'Executed',
            validation: VALID
        }
    };
}

function lineage(overrides: Partial<CdmOrderLineage> = {}): CdmOrderLineage {
    return {
        cdmRef: `cdm:order:${ORDER_ID}`,
        orderId: ORDER_ID,
        status: 'canceled',
        instructionQuantity: 1500,
        executedQuantity: 1000,
        canceledQuantity: 500,
        remainingQuantity: 0,
        remainingQuantityFormula: 'instructionQuantity - executedQuantity - canceledQuantity',
        quantityWarning: null,
        proposal: {
            executionType: 'OnVenue',
            executionTypeMeaning: ORDER_MEANING,
            versions: [step('proposed', 'k1', null), step('approved', 'k2', 'k1')],
            approval: {
                approved: true,
                party: 'cdm:party:traderx-matching-engine',
                timestamp: '2026-10-29T10:00:00Z',
                rejectedReason: null,
                stepStoreGlobalKey: 'k2'
            }
        },
        fills: [
            fill(1, 'trd-1', 750, 186.34, 750, 'Partial fill 1'),
            fill(2, 'trd-2', 250, 186.5, 1000, 'Partial fill 2')
        ],
        cancel: step('cancel', 'k5', 'k2', {
            object: { workflowState: { workflowStatus: 'Cancelled', comment: 'Unfilled remainder of 500 shares cancelled' } }
        }),
        parties: {
            account: { cdmRef: 'cdm:party:22214', role: 'Party2', accountId: 22214, name: 'Test Account 20' },
            dealer: { cdmRef: 'cdm:party:traderx-nyc', role: 'Party1', name: 'TraderX NYC' },
            venue: { cdmRef: 'cdm:party:traderx-matching-engine', role: 'ExecutionFacility', name: 'TraderX Matching Engine' }
        },
        security: { cdmRef: 'cdm:security:IBM', ticker: 'IBM', companyName: 'International Business Machines' },
        failures: [],
        pending: { trades: [], cancel: null },
        ...overrides
    };
}

function tradeLineage(tradeId: string, kind: 'fill' | 'direct'): CdmTradeLineage {
    const direct = kind === 'direct';
    return {
        cdmRef: `cdm:trade:${tradeId}`,
        tradeId,
        tradeState: {
            cdmRef: `cdm:trade:${tradeId}`,
            storeGlobalKey: 'ts-key',
            cdmGlobalKey: 'ts-cdm',
            positionState: 'Executed',
            validation: VALID,
            tradeId,
            previousStoreGlobalKey: null,
            quantity: direct ? 200 : 250,
            price: direct ? 181.25 : 186.5,
            side: direct ? 'Sell' : 'Buy',
            account: { cdmRef: 'cdm:party:22214', name: 'Test Account 20' },
            dealer: { cdmRef: 'cdm:party:traderx-nyc', name: 'TraderX NYC' },
            venue: direct ? null : { cdmRef: 'cdm:party:traderx-matching-engine', name: 'TraderX Matching Engine' },
            security: { cdmRef: 'cdm:security:IBM', ticker: 'IBM', companyName: 'International Business Machines' }
        },
        executionType: direct ? 'OffFacility' : 'OnVenue',
        executionTypeMeaning: direct ? DIRECT_MEANING : FILL_MEANING,
        producedBy: direct
            ? {
                cdmRef: `cdm:direct:${tradeId}`, storeGlobalKey: 'd-acc', kind: 'direct', orderId: null, fillNumber: null, label: null,
                lineage: `/cdm/trades/${tradeId}/lineage`,
                proposed: step('proposed', 'd-prop', null),
                accepted: step('accepted', 'd-acc', 'd-prop')
            }
            : {
                cdmRef: `cdm:order:${ORDER_ID}`, storeGlobalKey: 'f2a', kind: 'fill', orderId: ORDER_ID, fillNumber: 2, label: 'Partial fill 2',
                lineage: `/cdm/orders/${ORDER_ID}/lineage`,
                proposed: step('fill-proposed', 'f2p', null),
                accepted: step('fill-accepted', 'f2a', 'f2p')
            }
    };
}

function trade(tradeId: string): CdmTrade {
    return {
        cdmRef: `cdm:trade:${tradeId}`,
        tradeState: {
            storeGlobalKey: 'ts-key', cdmGlobalKey: 'ts-cdm', previousStoreGlobalKey: null,
            cdmType: 'cdm.event.common.TradeState', validation: VALID, createdAt: '2026-10-30T10:00:00Z',
            object: { state: { positionState: 'Executed' }, trade: { tradeDate: { value: '2026-10-29' } } }
        },
        producedBy: null,
        executionType: 'OnVenue',
        executionTypeMeaning: FILL_MEANING
    };
}

const SECURITY = {
    identifier: [
        { identifier: { value: 'IBM' }, identifierType: 'ExchangeCode' },
        { identifier: { value: 'XXIMQIJLGP45', meta: { scheme: 'https://traderx.finos.org/demo-identifier' } }, identifierType: 'ISIN' },
        { identifier: { value: 'BBG821ZC5JC3', meta: { scheme: 'https://traderx.finos.org/demo-identifier' } }, identifierType: 'FIGI' },
        { identifier: { value: 'IBM' }, identifierType: 'Name' }
    ],
    assetType: 'Security',
    securityType: 'Equity',
    equityType: { equityType: 'Ordinary' }
};

const ACCOUNT_PARTY = {
    partyId: [{ identifier: { value: '22214', meta: { scheme: 'https://traderx.finos.org/account-id' } } }],
    name: { value: 'Test Account 20' },
    person: [{
        personId: [{ value: { identifier: { value: 'user01', meta: { scheme: 'https://traderx.finos.org/logon-id' } } } }],
        firstName: 'Alice', surname: 'Johnson',
        contactInformation: { email: ['alice.johnson@example.com'] },
        meta: { externalKey: 'user01' }
    }],
    personRole: [{ personReference: { externalReference: 'user01' }, role: [{ value: 'Trader' }] }],
    account: { accountNumber: { value: '22214' }, accountType: { value: 'Client' }, servicingParty: { externalReference: 'traderx-nyc' } },
    meta: { externalKey: '22214' }
};

const ENTITIES = ['nyc', 'ldn', 'tky'].map((city) => ({
    partyId: [{ identifier: { value: `traderx-${city}`, meta: { scheme: 'https://traderx.finos.org/entity-id' } } }],
    name: { value: `TraderX ${city.toUpperCase()}` },
    meta: { externalKey: `traderx-${city}` }
}));

function withServicing(party: any, entity: string): any {
    return { ...party, account: { ...(party.account ?? {}), servicingParty: { externalReference: entity } } };
}

const VENUE_PARTY = {
    partyId: [{ identifier: { value: 'traderx-matching-engine', meta: { scheme: 'https://traderx.finos.org/venue-id' } } }],
    name: { value: 'TraderX Matching Engine' },
    meta: { externalKey: 'traderx-matching-engine' }
};

describe('CdmViewComponent', () => {
    let fixture: ComponentFixture<CdmViewComponent>;
    let component: CdmViewComponent;
    let cdm: jasmine.SpyObj<CdmService>;
    let params: BehaviorSubject<any>;
    let query: BehaviorSubject<any>;

    beforeEach(async () => {
        cdm = jasmine.createSpyObj<CdmService>('CdmService', ['orderLineage', 'tradeLineage', 'trade', 'party', 'security', 'entities', 'setServicingParty']);
        cdm.entities.and.returnValue(of(ENTITIES));
        cdm.setServicingParty.and.callFake((_id: number, entity: string) => of(withServicing(ACCOUNT_PARTY, entity)));
        cdm.orderLineage.and.returnValue(of<CdmResult<CdmOrderLineage>>({ status: 'ok', data: lineage() }));
        cdm.party.and.callFake((key: string | number) => of(String(key) === 'traderx-matching-engine' ? VENUE_PARTY : ACCOUNT_PARTY));
        cdm.security.and.returnValue(of(SECURITY));
        params = new BehaviorSubject(convertToParamMap({ kind: 'order', id: ORDER_ID }));
        query = new BehaviorSubject(convertToParamMap({}));

        await TestBed.configureTestingModule({
            declarations: [CdmViewComponent],
            imports: [RouterModule],
            providers: [
                provideRouter([]),
                { provide: CdmService, useValue: cdm },
                { provide: ActivatedRoute, useValue: { paramMap: params.asObservable(), queryParamMap: query.asObservable() } }
            ]
        }).compileComponents();
    });

    function render(): HTMLElement {
        fixture = TestBed.createComponent(CdmViewComponent);
        component = fixture.componentInstance;
        fixture.detectChanges();
        return fixture.nativeElement as HTMLElement;
    }

    function text(el: Element | null): string {
        return (el?.textContent ?? '').replace(/\s+/g, ' ').trim();
    }

    /** Labels of the top-level chain steps (not the rows nested inside them). */
    function labels(root: HTMLElement): string[] {
        return Array.from(root.querySelectorAll('.cdm-chain > .cdm-chain-step > .cdm-chain-body > .cdm-node-head .step-label'))
            .map((el) => text(el));
    }

    function fillTitles(root: HTMLElement): string[] {
        return Array.from(root.querySelectorAll('.cdm-fill .cdm-fill-title')).map((el) => text(el));
    }

    function useTrade(tradeId: string, kind: 'fill' | 'direct'): void {
        params.next(convertToParamMap({ kind: 'trade', id: tradeId }));
        cdm.tradeLineage.and.returnValue(of<CdmResult<CdmTradeLineage>>({ status: 'ok', data: tradeLineage(tradeId, kind) }));
        cdm.trade.and.returnValue(of<CdmResult<CdmTrade>>({ status: 'ok', data: trade(tradeId) }));
    }

    it('rendersOrderAsTreeWithFillsNested', () => {
        const root = render();

        expect(cdm.orderLineage).toHaveBeenCalledWith(ORDER_ID);
        // the order's own workflow: its proposal (with the fills inside it), then the cancel
        expect(labels(root)).toEqual(['Order proposal', 'Cancel (remainder 500)']);
        const proposal = root.querySelector('.cdm-chain > .cdm-step-proposal')!;
        expect(proposal.querySelectorAll('.cdm-fill').length).toBe(2);
        expect(fillTitles(root)).toEqual([
            'Partial fill 1 (750 @ $186.340) · 750 of 1,500 filled',
            'Partial fill 2 (250 @ $186.500) · 1,000 of 1,500 filled'
        ]);
        // the execution event and the trade state are never chain steps
        const chainText = Array.from(root.querySelectorAll('.cdm-chain > .cdm-chain-step')).map((li) => text(li.querySelector('.step-label')));
        expect(chainText.some((label) => /Execution business event|Trade state/.test(label))).toBeFalse();
        expect(root.querySelectorAll('.cdm-chain > .cdm-chain-step').length).toBe(2);
        // each fill shows its trade state inline, linking to the trade page
        const firstFill = root.querySelectorAll('.cdm-fill')[0] as HTMLElement;
        const tradeState = firstFill.querySelector('.cdm-fill-trade-state')!;
        expect(text(tradeState)).toContain('trd-1');
        expect(text(tradeState)).toContain('Executed');
        expect(tradeState.querySelector('a')!.getAttribute('href')).toBe('/cdm/trade/trd-1');
        // its proposed and accepted steps are nested and expandable
        expect(firstFill.querySelectorAll('.cdm-fill-step').length).toBe(0);
        (firstFill.querySelector('.cdm-fill-toggle') as HTMLElement).click();
        fixture.detectChanges();
        expect(Array.from(firstFill.querySelectorAll('.cdm-fill-step .cdm-node-label')).map((el) => text(el)))
            .toEqual(['Proposed', 'Accepted']);
        // quantities
        expect(root.querySelector('.cdm-executed')!.textContent).toContain('1,000');
        expect(root.querySelector('.cdm-canceled')!.textContent).toContain('500');
        expect(root.querySelector('.cdm-remaining')!.textContent).toContain('0');
        expect(text(root.querySelector('.cdm-quantities'))).toContain('canceled');
        // the cancel is selected by default; its keys and raw JSON are shown
        expect(text(root.querySelector('.cdm-chain-step.selected .step-label'))).toContain('Cancel');
        expect(root.querySelector('.cdm-selected')!.textContent).toContain('k5');
        expect(root.querySelector('.cdm-json')!.textContent).toContain('Unfilled remainder of 500 shares cancelled');
        // selecting a nested fill step shows it in the detail panel
        (firstFill.querySelectorAll('.cdm-fill-step')[1] as HTMLElement).click();
        fixture.detectChanges();
        expect(root.querySelector('.cdm-selected')!.textContent).toContain('f1a');
        // party card: client (Party2) with related person and servicing subsidiary, dealer (Party1), venue
        const party = text(root.querySelector('.party-card'));
        expect(party).toContain('Test Account 20');
        expect(party).toContain('Party2 · client');
        expect(party).toContain('Alice Johnson');
        expect(party).toContain('Trader');
        expect(text(root.querySelector('.cdm-dealer'))).toContain('TraderX NYC');
        expect(text(root.querySelector('.cdm-dealer'))).toContain('Party1 · dealer');
        expect(text(root.querySelector('.cdm-venue'))).toContain('TraderX Matching Engine');
        expect(text(root.querySelector('.cdm-venue'))).toContain('ExecutionFacility · venue');
        const select = root.querySelector('.cdm-servicing-select') as HTMLSelectElement;
        expect(Array.from(select.options).map((o) => o.textContent!.trim())).toEqual(['TraderX NYC', 'TraderX LDN', 'TraderX TKY']);
        expect(select.value).toBe('traderx-nyc');
    });

    it('changesServicingSubsidiary', () => {
        const root = render();
        const select = root.querySelector('.cdm-servicing-select') as HTMLSelectElement;
        select.value = 'traderx-ldn';
        select.dispatchEvent(new Event('change'));
        fixture.detectChanges();
        expect(cdm.setServicingParty).toHaveBeenCalledWith(22214, 'traderx-ldn');
        expect(component.accountParty!.servicingEntity).toBe('traderx-ldn');
        // the order keeps the dealer it was booked with, and says so
        expect(text(root.querySelector('.cdm-dealer-changed'))).toContain('now serviced by TraderX LDN');
    });

    it('labelsTheCurrentServicerAndTheDealerOnThisOrder', () => {
        const root = render();
        expect(text(root.querySelector('.cdm-servicing .cdm-k'))).toBe('Serviced by (now)');
        expect(text(root.querySelector('.cdm-dealer'))).toContain('Dealer on this order');
        expect(root.querySelector('.cdm-dealer-changed')).toBeNull();
    });

    it('showsAFillStepsEventIdentifierAndPutsStepFieldsFirstInTheJson', () => {
        const fills = lineage().fills;
        fills[0].accepted!.object = {
            businessEvent: { eventDate: '2026-10-29', after: [{ trade: {} }] },
            previousWorkflowStep: { globalReference: 'f1p', externalReference: 'trd-1:proposed' },
            timestamp: [{ dateTime: '2026-10-29T10:00:01Z', qualification: 'executionDateTime' }],
            eventIdentifier: [
                { issuer: { value: 'TraderX' }, assignedIdentifier: [{ identifier: { value: ORDER_ID, meta: { scheme: 'https://traderx.finos.org/order-id' } }, version: 1 }] },
                { issuer: { value: 'TraderX' }, assignedIdentifier: [{ identifier: { value: 'trd-1', meta: { scheme: 'https://traderx.finos.org/fill-id' } }, version: 1 }] }
            ],
            action: 'New',
            meta: { globalKey: 'f1a' }
        };
        cdm.orderLineage.and.returnValue(of<CdmResult<CdmOrderLineage>>({ status: 'ok', data: lineage({ fills }) }));
        const root = render();
        const firstFill = root.querySelectorAll('.cdm-fill')[0] as HTMLElement;
        (firstFill.querySelector('.cdm-fill-toggle') as HTMLElement).click();
        fixture.detectChanges();
        (firstFill.querySelectorAll('.cdm-fill-step')[1] as HTMLElement).click();
        component.showJson = true;
        fixture.detectChanges();

        const identifiers = text(root.querySelector('.cdm-selected-identifiers'));
        expect(identifiers).toContain(`order-id = ${ORDER_ID} v1`);
        expect(identifiers).toContain('fill-id = trd-1 v1');
        expect(text(root.querySelector('.cdm-selected-previous-step'))).toContain('f1p');
        const json = root.querySelector('.cdm-json')!.textContent!;
        expect(json.indexOf('"eventIdentifier"')).toBeLessThan(json.indexOf('"businessEvent"'));
        expect(json.indexOf('"previousWorkflowStep"')).toBeLessThan(json.indexOf('"businessEvent"'));
    });

    it('stepFieldsFirstLeavesOtherObjectsAlone', () => {
        const tradeState = { trade: { tradeIdentifier: [] }, state: {}, meta: {} };
        expect(stepFieldsFirst(tradeState)).toBe(tradeState);
        const ordered = stepFieldsFirst({ proposedEvent: {}, timestamp: [], eventIdentifier: [], action: 'New', meta: {} });
        expect(Object.keys(ordered)).toEqual(['eventIdentifier', 'action', 'timestamp', 'proposedEvent', 'meta']);
    });

    it('showsApprovalBadge', () => {
        const root = render();
        expect(text(root.querySelector('.cdm-step-proposal .cdm-approval'))).toBe('Approved by TraderX Matching Engine');
        // the proposal's versions (proposed, approved) are listed inside it
        expect(Array.from(root.querySelectorAll('.cdm-step-proposal .cdm-version .cdm-node-label')).map((el) => text(el)))
            .toEqual(['Proposed', 'Approved']);
    });

    it('showsRejectionReasonInTheApprovalBadge', () => {
        cdm.orderLineage.and.returnValue(of<CdmResult<CdmOrderLineage>>({
            status: 'ok',
            data: lineage({
                status: 'rejected', executedQuantity: 0, canceledQuantity: 0, fills: [], cancel: null,
                proposal: {
                    executionType: 'OnVenue', executionTypeMeaning: ORDER_MEANING,
                    versions: [step('proposed', 'r1', null), step('rejected', 'r2', 'r1')],
                    approval: { approved: false, party: 'cdm:party:traderx-matching-engine', timestamp: null, rejectedReason: 'invalid order payload', stepStoreGlobalKey: 'r2' }
                }
            })
        }));

        const root = render();

        const badge = root.querySelector('.cdm-approval')!;
        expect(text(badge)).toBe('Rejected: invalid order payload');
        expect(badge.classList).toContain('cdm-approval-rejected');
        expect(labels(root)).toEqual(['Order proposal']);
        expect(root.querySelectorAll('.cdm-fill').length).toBe(0);
    });

    it('executionTypeCaptionShown', () => {
        const root = render();

        const proposalType = root.querySelector('.cdm-step-proposal .cdm-proposal-execution-type')!;
        expect(text(proposalType.querySelector('.cdm-execution-type'))).toBe('OnVenue');
        expect(text(proposalType.querySelector('.cdm-execution-type-meaning'))).toBe(ORDER_MEANING);
        expect(proposalType.querySelector('.cdm-execution-type')!.getAttribute('title')).toBe(ORDER_MEANING);
        const fills = Array.from(root.querySelectorAll('.cdm-fill')) as HTMLElement[];
        for (const fillEl of fills) {
            expect(text(fillEl.querySelector('.cdm-execution-type'))).toBe('OnVenue');
            expect(text(fillEl.querySelector('.cdm-execution-type-meaning'))).toBe(FILL_MEANING);
        }
    });

    it('shows the fill label the API gives, including an over-fill with its warning', () => {
        const fills = [
            fill(1, 'trd-1', 1000, 186.34, 1000, 'Full fill'),
            fill(2, 'trd-2', 250, 186.5, 1250, 'Partial fill 2')
        ];
        cdm.orderLineage.and.returnValue(of<CdmResult<CdmOrderLineage>>({
            status: 'ok',
            data: lineage({
                instructionQuantity: 1000, executedQuantity: 1250, canceledQuantity: 0, status: 'filled', cancel: null, fills,
                quantityWarning: 'Executed quantity 1250 exceeds the instruction quantity 1000'
            })
        }));

        const root = render();

        expect(fillTitles(root)).toEqual([
            'Full fill (1,000 @ $186.340) · 1,000 of 1,000 filled',
            'Partial fill 2 (250 @ $186.500) · 1,250 of 1,000 filled'
        ]);
        expect(root.textContent).toContain('exceeds the instruction quantity');
    });

    it('showsInvalidBadgeWhenValidationInvalid', () => {
        const order = lineage();
        order.fills[0] = { ...order.fills[0], accepted: { ...order.fills[0].accepted!, validation: { status: 'INVALID', messages: ['TradeLot: priceQuantity is required'] } } };
        cdm.orderLineage.and.returnValue(of<CdmResult<CdmOrderLineage>>({ status: 'ok', data: order }));

        const root = render();

        const firstFill = root.querySelectorAll('.cdm-fill')[0] as HTMLElement;
        // the fill's own badge is the worst of its steps and trade state
        expect(firstFill.querySelector('.cdm-fill-head .cdm-validation')!.classList).toContain('cdm-badge-invalid');
        // a fill with a problem opens on its own
        const accepted = firstFill.querySelectorAll('.cdm-fill-step')[1] as HTMLElement;
        const badge = accepted.querySelector('.cdm-validation') as HTMLElement;
        expect(badge.classList).toContain('cdm-badge-invalid');
        expect(badge.textContent).toContain('INVALID');
        expect(badge.getAttribute('title')).toContain('priceQuantity is required');
        expect((root.querySelectorAll('.cdm-fill')[1] as HTMLElement).querySelector('.cdm-badge-invalid')).toBeNull();

        badge.click();
        fixture.detectChanges();
        expect(accepted.querySelector('.cdm-validation-messages')!.textContent).toContain('priceQuantity is required');
    });

    it('highlights the fill named in the query', () => {
        query.next(convertToParamMap({ fill: '2' }));

        const root = render();

        const highlighted = root.querySelector('.cdm-fill.highlight') as HTMLElement;
        expect(text(highlighted.querySelector('.cdm-fill-title'))).toContain('Partial fill 2');
        expect(highlighted.querySelectorAll('.cdm-fill-step').length).toBe(2);
        expect(root.querySelector('.cdm-selected')!.textContent).toContain('f2a');
    });

    it('tradePageLeadsWithTradeState', () => {
        useTrade('trd-2', 'fill');

        const root = render();

        expect(cdm.tradeLineage).toHaveBeenCalledWith('trd-2');
        expect(cdm.orderLineage).not.toHaveBeenCalled();
        const card = root.querySelector('.cdm-trade-state-card')!;
        const producedBy = root.querySelector('.cdm-produced-by')!;
        expect(card.compareDocumentPosition(producedBy) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
        const cardText = text(card);
        for (const value of ['trd-2', '250', '$186.500', 'Buy', 'Test Account 20', 'TraderX Matching Engine', 'IBM', 'Executed', 'OnVenue', FILL_MEANING]) {
            expect(cardText).toContain(value);
        }
        // the trade state is selected, with its stored object
        expect(root.querySelector('.cdm-selected')!.textContent).toContain('ts-key');
        expect(root.querySelector('.cdm-json')!.textContent).toContain('positionState');
        expect(component.quantities?.instruction).toBeNull();
        expect(component.quantities?.executed).toBe(250);
        // no lineage chain step stands for the event or the trade state
        expect(labels(root).some((label) => /business event|Trade state/i.test(label))).toBeFalse();
    });

    it('tradePageLinksProducingFill', () => {
        useTrade('trd-2', 'fill');

        const root = render();

        const producedBy = root.querySelector('.cdm-produced-by')!;
        expect(text(producedBy)).toContain(`Produced by: fill 2 of order ${ORDER_ID}`);
        const link = producedBy.querySelector('a.cdm-produced-by-link')!;
        expect(link.getAttribute('href')).toBe(`/cdm/order/${ORDER_ID}?fill=2`);
        expect(text(producedBy)).toContain('Partial fill 2');
        expect(Array.from(producedBy.querySelectorAll('.cdm-chain-step .step-label')).map((el) => text(el)))
            .toEqual(['Proposed', 'Accepted']);
    });

    it('directTradeShowsDirectWorkflow', () => {
        useTrade('trd-9', 'direct');

        const root = render();

        const producedBy = root.querySelector('.cdm-produced-by')!;
        expect(text(producedBy)).toContain('Direct trade');
        expect(text(producedBy)).not.toContain('Produced by: fill');
        expect(text(producedBy)).toContain('cdm:direct:trd-9');
        expect(Array.from(producedBy.querySelectorAll('.cdm-chain-step .step-label')).map((el) => text(el)))
            .toEqual(['Proposed', 'Accepted']);
        const card = root.querySelector('.cdm-trade-state-card')!;
        expect(text(card.querySelector('.cdm-execution-type'))).toBe('OffFacility');
        expect(text(card.querySelector('.cdm-execution-type-meaning'))).toBe(DIRECT_MEANING);
        expect(text(card)).toContain('Sell');
        expect(text(card.querySelector('.cdm-trade-dealer'))).toContain('TraderX NYC');
        expect(text(card.querySelector('.cdm-trade-venue'))).toContain('none (off facility)');
        expect(root.querySelector('.cdm-venue')).toBeNull();
        expect(text(root.querySelector('.cdm-no-venue'))).toContain('No venue');
    });

    it('shows a trade state without a known producer', () => {
        params.next(convertToParamMap({ kind: 'trade', id: 'trd-x' }));
        cdm.tradeLineage.and.returnValue(of<CdmResult<CdmTradeLineage>>({ status: 'ok', data: { ...tradeLineage('trd-x', 'fill'), producedBy: null } }));
        cdm.trade.and.returnValue(of<CdmResult<CdmTrade>>({ status: 'pending', cdmRef: 'cdm:trade:trd-x' }));

        const root = render();

        expect(component.state).toBe('ready');
        expect(text(root.querySelector('.cdm-produced-by'))).toContain('No stored workflow produced this trade state');
        const stats = text(root.querySelector('.cdm-quantities'));
        expect(stats).toContain('Executed');
        expect(stats).not.toContain('Instructed');
        expect(stats).not.toContain('Remaining');
        expect(stats).not.toContain('Canceled');
    });

    it('showsDemoIdentifierLabel', () => {
        const root = render();

        const rows = Array.from(root.querySelectorAll('.security-card .security-identifier')) as HTMLElement[];
        const byType = (type: string) => rows.find((row) => row.getAttribute('data-type') === type)!;
        expect(byType('ISIN').textContent).toContain('XXIMQIJLGP45');
        expect(byType('ISIN').querySelector('.cdm-demo-label')!.textContent).toContain('demo identifier');
        expect(byType('FIGI').textContent).toContain('BBG821ZC5JC3');
        expect(byType('FIGI').querySelector('.cdm-demo-label')!.textContent).toContain('demo identifier');
        expect(byType('ExchangeCode').querySelector('.cdm-demo-label')).toBeNull();
        expect(cdm.security).toHaveBeenCalledWith('IBM');
    });

    it('showsPendingStateFor404Pending', () => {
        cdm.orderLineage.and.returnValue(of<CdmResult<CdmOrderLineage>>({ status: 'pending', cdmRef: `cdm:order:${ORDER_ID}` }));
        jasmine.clock().install();
        try {
            const root = render();

            expect(component.state).toBe('pending');
            expect(root.querySelector('.cdm-pending')!.textContent).toContain('CDM record is being built');
            expect(root.querySelector('.cdm-pending')!.textContent).toContain(`cdm:order:${ORDER_ID}`);
            expect(root.querySelectorAll('.cdm-chain-step').length).toBe(0);

            // auto-retry: once the record exists the tree renders
            cdm.orderLineage.and.returnValue(of<CdmResult<CdmOrderLineage>>({ status: 'ok', data: lineage() }));
            jasmine.clock().tick(CdmViewComponent.RETRY_INTERVAL_MS + 1);
            fixture.detectChanges();
            expect(cdm.orderLineage).toHaveBeenCalledTimes(2);
            expect(component.state).toBe('ready');
            expect(root.querySelector('.cdm-pending')).toBeNull();
            expect(labels(root).length).toBe(2);
            expect(root.querySelectorAll('.cdm-fill').length).toBe(2);
        } finally {
            jasmine.clock().uninstall();
        }
    });

    it('gives up auto-retrying after a short time and offers a manual retry', () => {
        cdm.orderLineage.and.returnValue(of<CdmResult<CdmOrderLineage>>({ status: 'pending', cdmRef: `cdm:order:${ORDER_ID}` }));
        jasmine.clock().install();
        try {
            const root = render();
            for (let i = 0; i < CdmViewComponent.MAX_PENDING_RETRIES; i++) {
                jasmine.clock().tick(CdmViewComponent.RETRY_INTERVAL_MS + 1);
            }
            fixture.detectChanges();
            expect(component.state).toBe('pending-timeout');
            expect(cdm.orderLineage).toHaveBeenCalledTimes(CdmViewComponent.MAX_PENDING_RETRIES + 1);
            expect(root.querySelector('.cdm-pending')!.textContent).toContain('CDM record is being built');
            expect(root.querySelector('.cdm-pending button')).not.toBeNull();
        } finally {
            jasmine.clock().uninstall();
        }
    });
});
