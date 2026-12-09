import { NO_ERRORS_SCHEMA } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActivatedRoute, convertToParamMap, provideRouter, Router, RouterModule } from '@angular/router';
import { of, throwError } from 'rxjs';
import { HttpErrorResponse } from '@angular/common/http';
import { AccountService } from '../service/account.service';
import { OrderAdminService } from '../service/order-admin.service';
import { PositionService } from '../service/position.service';
import { CdmHomeComponent } from './cdm-home.component';
import { CdmPositions, CdmResult, CdmService } from './cdm.service';

const VALID = { status: 'VALID', messages: [] as string[] };

function positions(): CdmPositions {
    return {
        cdmRef: 'cdm:position:22214',
        cdmType: 'cdm.event.position.PortfolioState',
        storeGlobalKey: 'p-key',
        cdmGlobalKey: 'p-cdm',
        validation: VALID,
        positions: [
            {
                cdmRef: 'cdm:position:22214:IBM',
                security: 'IBM',
                quantity: 800,
                trades: [
                    { tradeId: 'trd-1', cdmRef: 'cdm:trade:trd-1', signedQuantity: 750, price: 179.5, side: 'Buy', executedAt: '2026-10-29T14:30:05Z' },
                    { tradeId: 'trd-3', cdmRef: 'cdm:trade:trd-3', signedQuantity: 250, price: 179.5, side: 'Buy', executedAt: '2026-10-29T14:30:10Z' },
                    // the API may send the string "null" for a missing time
                    { tradeId: 'trd-100', cdmRef: 'cdm:trade:trd-100', signedQuantity: -200, price: 181.25, side: 'Sell', executedAt: 'null' }
                ]
            },
            {
                cdmRef: 'cdm:position:22214:MSFT',
                security: 'MSFT',
                quantity: 100,
                trades: [
                    { tradeId: 'trd-7', cdmRef: 'cdm:trade:trd-7', signedQuantity: 100, price: 410, side: 'Buy', executedAt: '2026-10-29T15:00:00Z' }
                ]
            }
        ]
    };
}

describe('CdmHomeComponent', () => {
    let fixture: ComponentFixture<CdmHomeComponent>;
    let cdm: jasmine.SpyObj<CdmService>;

    beforeEach(async () => {
        cdm = jasmine.createSpyObj<CdmService>('CdmService', ['validationSummary', 'rejections', 'orderLineage', 'tradeLineage', 'positions', 'entities', 'setServicingParty']);
        cdm.entities.and.returnValue(of(['nyc', 'ldn', 'tky'].map((k) => ({
            name: { value: `TraderX ${k.toUpperCase()}` }, meta: { externalKey: `traderx-${k}` }
        }))));
        cdm.setServicingParty.and.returnValue(of({}));
        cdm.validationSummary.and.returnValue(of({
            objects: { total: 0, byStatus: {}, byType: {} }, latest: { total: 0, byStatus: {} }, notValid: [],
            failures: { total: 0, recent: [] }, pending: { trades: 0, cancels: 0 }
        }));
        cdm.rejections.and.returnValue(of({ count: 0, rejections: [] }));
        cdm.positions.and.returnValue(of<CdmResult<CdmPositions>>({ status: 'ok', data: positions() }));
        const accountService = jasmine.createSpyObj<AccountService>('AccountService', ['getAccounts']);
        accountService.getAccounts.and.returnValue(of([
            { id: 22214, displayName: 'Test Account 20', servicingPartyRef: 'cdm:party:traderx-nyc', servicingPartyName: 'TraderX NYC' },
            { id: 62654, displayName: 'Hedge Fund TXY1', servicingPartyRef: 'cdm:party:traderx-ldn', servicingPartyName: 'TraderX LDN' }
        ]));
        const orderAdmin = jasmine.createSpyObj<OrderAdminService>('OrderAdminService', ['getOrders']);
        orderAdmin.getOrders.and.returnValue(of([]));
        const positionService = jasmine.createSpyObj<PositionService>('PositionService', ['getTrades']);
        positionService.getTrades.and.returnValue(of([]));

        await TestBed.configureTestingModule({
            declarations: [CdmHomeComponent],
            imports: [RouterModule],
            schemas: [NO_ERRORS_SCHEMA],
            providers: [
                provideRouter([]),
                { provide: CdmService, useValue: cdm },
                { provide: AccountService, useValue: accountService },
                { provide: OrderAdminService, useValue: orderAdmin },
                { provide: PositionService, useValue: positionService },
                { provide: ActivatedRoute, useValue: { snapshot: { queryParamMap: convertToParamMap({}) } } }
            ]
        }).compileComponents();
        spyOn(TestBed.inject(Router), 'navigate').and.resolveTo(true);
    });

    function render(): HTMLElement {
        fixture = TestBed.createComponent(CdmHomeComponent);
        fixture.detectChanges();
        return fixture.nativeElement as HTMLElement;
    }

    function text(el: Element | null): string {
        return (el?.textContent ?? '').replace(/\s+/g, ' ').trim();
    }

    it('showsTheSelectedAccountsServicingSubsidiaryAndSwitchesIt', () => {
        const root = render();
        const select = root.querySelector('.cdm-home-servicing-select') as HTMLSelectElement;
        expect(select.options[select.selectedIndex].text.trim()).toBe('TraderX NYC');

        select.value = 'traderx-tky';
        select.dispatchEvent(new Event('change'));
        fixture.detectChanges();

        expect(cdm.setServicingParty).toHaveBeenCalledWith(22214, 'traderx-tky');
        const tky = root.querySelector('.cdm-relationships tr[data-entity="traderx-tky"]');
        expect(text(tky)).toContain('Test Account 20 (22214)');
    });

    it('putsTheSelectBackWhenTheSwitchFails', () => {
        cdm.setServicingParty.and.returnValue(throwError(() => new HttpErrorResponse({ status: 503 })));
        const root = render();
        const select = root.querySelector('.cdm-home-servicing-select') as HTMLSelectElement;

        select.value = 'traderx-tky';
        select.dispatchEvent(new Event('change'));
        fixture.detectChanges();

        expect(select.value).toBe('traderx-nyc');
        expect(root.querySelector('.cdm-home-servicing')!.textContent).toContain('Could not change the servicing subsidiary');
        expect(root.querySelector('.cdm-relationships tr[data-entity="traderx-nyc"]')!.textContent).toContain('Test Account 20');
    });

    it('listsTradingRelationshipsBySubsidiary', () => {
        const root = render();
        const rows = Array.from(root.querySelectorAll('.cdm-relationships tbody tr')) as HTMLElement[];
        expect(rows.map((row) => text(row.querySelector('td')))).toEqual(['TraderX NYC', 'TraderX LDN', 'TraderX TKY']);
        expect(text(rows[0])).toContain('Test Account 20 (22214)');
        expect(text(rows[1])).toContain('Hedge Fund TXY1 (62654)');
        expect(text(rows[2])).toContain('none');
    });

    it('positionsListTradeStatesSummingToQuantity', () => {
        const root = render();

        expect(cdm.positions).toHaveBeenCalledWith(22214);
        const rows = Array.from(root.querySelectorAll('.cdm-positions .cdm-position')) as HTMLElement[];
        expect(rows.map((row) => text(row.querySelector('.cdm-position-security')))).toEqual(['IBM', 'MSFT']);
        expect(rows.map((row) => text(row.querySelector('.cdm-position-quantity')))).toEqual(['800', '100']);
        expect(text(rows[0].querySelector('.cdm-position-toggle'))).toContain('3 trade states');
        // collapsed until opened
        expect(root.querySelectorAll('.cdm-position-trade').length).toBe(0);

        (rows[0].querySelector('.cdm-position-toggle') as HTMLElement).click();
        fixture.detectChanges();

        const trades = Array.from(root.querySelectorAll('.cdm-position-trade')) as HTMLElement[];
        expect(trades.length).toBe(3);
        expect(trades.map((row) => row.querySelector('a')!.getAttribute('href')))
            .toEqual(['/cdm/trade/trd-1', '/cdm/trade/trd-3', '/cdm/trade/trd-100']);
        const signed = trades.map((row) => Number(text(row.querySelector('.cdm-signed-quantity')).replace(/[,+]/g, '')));
        expect(signed).toEqual([750, 250, -200]);
        expect(signed.reduce((sum, value) => sum + value, 0)).toBe(800);
        expect(text(root.querySelector('.cdm-position-sum'))).toContain('Sum of trade states: 800');
        expect(text(root.querySelector('.cdm-position-sum'))).toContain('matches the holding');
        // a missing time ("null") reads as a dash, not as a date
        expect(text(trades[2].querySelector('.cdm-executed-at'))).toBe('-');
    });

    it('says an account without CDM trades has none yet (404 pending), not that positions are unavailable', () => {
        cdm.positions.and.returnValue(of<CdmResult<CdmPositions>>({ status: 'pending', cdmRef: 'cdm:position:22214' }));

        const root = render();

        const section = text(root.querySelector('.cdm-positions'));
        expect(section).toContain('No CDM trades for this account yet');
        expect(section).not.toContain('unavailable');
        expect(root.querySelectorAll('.cdm-position').length).toBe(0);
    });

    it('says positions are unavailable on a real error', () => {
        cdm.positions.and.returnValue(throwError(() => new HttpErrorResponse({ status: 503, statusText: 'Service Unavailable' })));

        const root = render();

        const section = text(root.querySelector('.cdm-positions'));
        expect(section).toContain('CDM positions are unavailable');
        expect(section).not.toContain('No CDM trades for this account yet');
    });

    it('computes row badges from the fill-nested lineage shape', () => {
        const step = (key: string, status = 'VALID') => ({
            storeGlobalKey: key, cdmGlobalKey: key, previousStoreGlobalKey: null, cdmType: 'cdm.event.workflow.WorkflowStep',
            validation: { status, messages: status === 'VALID' ? [] : ['bad'] }, stepType: 'proposed', timestamp: null
        });
        const orderAdmin = TestBed.inject(OrderAdminService) as jasmine.SpyObj<OrderAdminService>;
        orderAdmin.getOrders.and.returnValue(of([{ orderId: 'ord-1', updatedAt: '2026-10-29T10:00:00Z' } as any]));
        cdm.orderLineage.and.returnValue(of({
            status: 'ok',
            data: {
                status: 'filled', failures: [],
                proposal: { versions: [step('k1'), step('k2')] },
                fills: [{ proposed: step('f1p'), accepted: step('f1a', 'NOT_QUALIFIED'), tradeState: { validation: { status: 'VALID', messages: [] } } }],
                cancel: null
            } as any
        }));

        const root = render();

        const badge = root.querySelector('.cdm-orders .cdm-badge')!;
        expect(text(badge)).toBe('NOT_QUALIFIED');
        expect(badge.getAttribute('title')).toContain('5 CDM object(s) validated');
    });

    it('marks an order whose CDM mapping failed as FAILED, not pending, with the reason', () => {
        const orderAdmin = TestBed.inject(OrderAdminService) as jasmine.SpyObj<OrderAdminService>;
        orderAdmin.getOrders.and.returnValue(of([{ orderId: 'ord-9', updatedAt: '2026-10-29T10:00:00Z' } as any]));
        cdm.orderLineage.and.returnValue(of({
            status: 'ok',
            data: {
                status: 'pending', proposal: { versions: [] }, fills: [], cancel: null,
                failures: [{ id: 1, cdmRef: 'cdm:order:ord-9', stage: 'order',
                    message: 'IllegalArgumentException: unknown security: ZZZZ', failedAt: '2026-10-29T10:00:01Z' }]
            } as any
        }));

        const root = render();

        const badge = root.querySelector('.cdm-orders .cdm-badge')!;
        expect(text(badge)).toBe('FAILED');
        expect(badge.className).toContain('cdm-badge-invalid');
        expect(badge.getAttribute('title')).toContain('unknown security: ZZZZ');
        expect(text(root.querySelector('.cdm-orders tbody tr'))).toContain('not mapped');
        expect(text(root.querySelector('.cdm-orders tbody tr'))).not.toContain('pending');
    });

    it('lists recent lifecycle failures with a link to the record and the reason', () => {
        cdm.validationSummary.and.returnValue(of({
            objects: { total: 0, byStatus: {}, byType: {} }, latest: { total: 0, byStatus: {} }, notValid: [],
            failures: { total: 1, recent: [{ id: 1, cdmRef: 'cdm:order:ord-9', stage: 'order',
                message: 'IllegalArgumentException: unknown security: ZZZZ', failedAt: '2026-10-29T10:00:01Z' }] },
            pending: { trades: 0, cancels: 0 }
        } as any));

        const root = render();

        const row = root.querySelector('.cdm-failures tbody tr')!;
        expect(text(row)).toContain('order');
        expect(text(row)).toContain('unknown security: ZZZZ');
        expect(row.querySelector('a')?.getAttribute('href')).toBe('/cdm/order/ord-9');
    });

    it('shows no failures section when there are none', () => {
        const root = render();
        expect(root.querySelector('.cdm-failures')).toBeNull();
    });
});
