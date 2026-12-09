import { Component, OnDestroy, OnInit } from '@angular/core';
import { ActivatedRoute, Router } from '@angular/router';
import { from, of, Subscription } from 'rxjs';
import { catchError, map, mergeMap } from 'rxjs/operators';
import { Account } from '../model/account.model';
import { OrderRecord } from '../model/order.model';
import { Trade } from '../model/trade.model';
import { AccountService } from '../service/account.service';
import { OrderAdminService } from '../service/order-admin.service';
import { PositionService } from '../service/position.service';
import { CdmPosition, CdmPositions, CdmRejection, CdmService, CdmValidation, CdmValidationSummary, CdmLifecycleFailure } from './cdm.service';
import { badgeClass, cdmViewPath, partyView, PartyView, formatPrice, formatQuantity, isoTimeOrNull, worstValidation } from './cdm-presentation';

/** Validation badge of one row: the worst result over the row's stored CDM objects. */
export interface RowBadge {
    status: string;
    lineageStatus: string | null;
    title: string;
}

/**
 * CDM overview (`/cdm`): validation summary across cdm-service, then for the selected account its
 * recent orders and trades (each with the worst validation result of its CDM lineage and a link to
 * the lineage view), its positions (each with the trade states that sum to it) and its rejected
 * order requests.
 */
@Component({
    standalone: false,
    selector: 'app-cdm-home',
    templateUrl: './cdm-home.component.html',
    styleUrls: ['./cdm-home.component.scss']
})
export class CdmHomeComponent implements OnInit, OnDestroy {
    static readonly DEFAULT_ACCOUNT_ID = 22214;
    static readonly ROW_LIMIT = 15;
    static readonly BADGE_CONCURRENCY = 4;

    accounts: Account[] = [];
    account?: Account;
    summary: CdmValidationSummary | null = null;
    summaryError = false;
    orders: OrderRecord[] = [];
    trades: Trade[] = [];
    rejections: CdmRejection[] = [];
    positions: CdmPositions | null = null;
    positionsError = false;
    /** cdm-service has no PortfolioState for the account: it has no CDM trades yet (a normal state, not an error). */
    positionsPending = false;
    expandedPositions = new Set<string>();
    orderBadges: { [orderId: string]: RowBadge } = {};
    tradeBadges: { [tradeId: string]: RowBadge } = {};
    loadingRows = false;
    /** TraderX subsidiaries that can service a client (CDM parties), in seed order. */
    entities: PartyView[] = [];
    servicingSaving = false;
    servicingError: string | null = null;

    readonly badgeClass = badgeClass;
    readonly formatQuantity = formatQuantity;
    readonly formatPrice = formatPrice;
    readonly cdmViewPath = cdmViewPath;
    readonly isoTimeOrNull = isoTimeOrNull;

    private subs: Subscription[] = [];
    private scopeSubs: Subscription[] = [];

    constructor(
        private cdm: CdmService,
        private accountService: AccountService,
        private orderAdminService: OrderAdminService,
        private positionService: PositionService,
        private route: ActivatedRoute,
        private router: Router
    ) {}

    ngOnInit(): void {
        this.subs.push(this.cdm.validationSummary().subscribe({
            next: (summary) => (this.summary = summary),
            error: () => (this.summaryError = true)
        }));
        this.subs.push(this.cdm.entities().pipe(catchError(() => of([] as any[]))).subscribe((entities) => {
            this.entities = (entities ?? []).map((entity) => partyView(entity))
                .filter((entity): entity is PartyView => entity != null);
        }));
        this.subs.push(this.accountService.getAccounts().subscribe((accounts) => {
            this.accounts = accounts ?? [];
            const requested = Number(this.route.snapshot.queryParamMap.get('accountId'));
            const pick = this.accounts.find((a) => a.id === requested)
                ?? this.accounts.find((a) => a.id === CdmHomeComponent.DEFAULT_ACCOUNT_ID)
                ?? this.accounts[0];
            if (pick) {
                this.selectAccount(pick, false);
            }
        }));
    }

    ngOnDestroy(): void {
        this.subs.forEach((sub) => sub.unsubscribe());
        this.scopeSubs.forEach((sub) => sub.unsubscribe());
    }

    onAccountChange(account: Account): void {
        this.selectAccount(account, true);
    }

    /** Key of the subsidiary servicing an account (from its servicingPartyRef cdm:party:<key>). */
    servicingKey(account: Account | undefined): string | null {
        const ref = account?.servicingPartyRef;
        return ref ? ref.replace(/^cdm:party:/, '') : null;
    }

    /** Each subsidiary with the clients it services (the trading relationships), then any unassigned accounts. */
    relationships(): { key: string | null; name: string; accounts: Account[] }[] {
        const rows = this.entities.map((entity) => ({
            key: entity.externalKey,
            name: entity.name ?? entity.externalKey ?? '-',
            accounts: this.accounts.filter((account) => this.servicingKey(account) === entity.externalKey)
        }));
        const known = new Set(rows.map((row) => row.key));
        const others = this.accounts.filter((account) => !known.has(this.servicingKey(account)));
        return others.length ? [...rows, { key: null, name: 'Not assigned', accounts: others }] : rows;
    }

    /** Makes another subsidiary service the selected account; later orders and trades face it. */
    changeServicingEntity(entity: string, select?: HTMLSelectElement): void {
        const account = this.account;
        if (!account || !entity || entity === this.servicingKey(account)) {
            return;
        }
        this.servicingSaving = true;
        this.servicingError = null;
        this.subs.push(this.cdm.setServicingParty(account.id, entity).subscribe({
            next: () => {
                const name = this.entities.find((e) => e.externalKey === entity)?.name ?? entity;
                const updated: Account = { ...account, servicingPartyRef: `cdm:party:${entity}`, servicingPartyName: name };
                this.accounts = this.accounts.map((a) => (a.id === account.id ? updated : a));
                this.account = updated;
                this.servicingSaving = false;
            },
            error: () => {
                this.servicingError = 'Could not change the servicing subsidiary';
                this.servicingSaving = false;
                // the select shows the user's choice; put it back to the subsidiary that still applies
                if (select) {
                    select.value = this.servicingKey(account) ?? '';
                }
            }
        }));
    }

    countOf(status: string): number {
        return this.summary?.objects?.byStatus?.[status] ?? 0;
    }

    togglePosition(position: CdmPosition): void {
        if (this.expandedPositions.has(position.security)) {
            this.expandedPositions.delete(position.security);
        } else {
            this.expandedPositions.add(position.security);
        }
    }

    /** Sum of the signed quantities of the trade states listed under a position. */
    tradeSum(position: CdmPosition): number {
        return (position.trades ?? []).reduce((sum, trade) => sum + (trade.signedQuantity ?? 0), 0);
    }

    private selectAccount(account: Account, updateUrl: boolean): void {
        this.account = account;
        if (updateUrl) {
            this.router.navigate([], { relativeTo: this.route, queryParams: { accountId: account.id }, replaceUrl: true });
        }
        this.loadScope(account.id);
    }

    private loadScope(accountId: number): void {
        this.scopeSubs.forEach((sub) => sub.unsubscribe());
        this.scopeSubs = [];
        this.orders = [];
        this.trades = [];
        this.rejections = [];
        this.positions = null;
        this.positionsError = false;
        this.positionsPending = false;
        this.expandedPositions.clear();
        this.orderBadges = {};
        this.tradeBadges = {};
        this.loadingRows = true;

        this.scopeSubs.push(this.orderAdminService.getOrders(accountId, 'all').pipe(catchError(() => of([] as OrderRecord[])))
            .subscribe((orders) => {
                this.orders = [...(orders ?? [])]
                    .sort((a, b) => this.epoch(b.updatedAt) - this.epoch(a.updatedAt))
                    .slice(0, CdmHomeComponent.ROW_LIMIT);
                this.loadingRows = false;
                this.loadOrderBadges(this.orders.map((order) => order.orderId));
            }));
        this.scopeSubs.push(this.positionService.getTrades(accountId).pipe(catchError(() => of([] as Trade[])))
            .subscribe((trades) => {
                this.trades = [...(trades ?? [])]
                    .sort((a, b) => this.epoch(b.created) - this.epoch(a.created))
                    .slice(0, CdmHomeComponent.ROW_LIMIT);
                this.loadTradeBadges(this.trades.map((trade) => trade.id));
            }));
        this.scopeSubs.push(this.cdm.positions(accountId).subscribe({
            next: (result) => {
                this.positions = result.status === 'ok' ? result.data : null;
                this.positionsPending = result.status === 'pending';
            },
            error: () => (this.positionsError = true)
        }));
        this.scopeSubs.push(this.cdm.rejections(accountId).pipe(catchError(() => of(null)))
            .subscribe((result) => {
                this.rejections = [...(result?.rejections ?? [])].reverse(); // newest first
            }));
    }

    private loadOrderBadges(orderIds: string[]): void {
        this.scopeSubs.push(from(orderIds).pipe(
            mergeMap((orderId) => this.cdm.orderLineage(orderId).pipe(
                map((result): [string, RowBadge] => {
                    if (result.status === 'pending') {
                        return [orderId, { status: 'pending', lineageStatus: null, title: 'CDM record is being built' }];
                    }
                    const lineage = result.data;
                    // the order's versions, each fill's two steps and trade state, and the cancel
                    const results: (CdmValidation | null)[] = [
                        ...(lineage.proposal?.versions ?? []).map((step) => step.validation),
                        ...(lineage.fills ?? []).flatMap((fill) => [
                            fill.proposed?.validation ?? null,
                            fill.accepted?.validation ?? null,
                            fill.tradeState?.validation ?? null
                        ]),
                        lineage.cancel?.validation ?? null
                    ];
                    return [orderId, this.badge(results, lineage.status, lineage.failures ?? [])];
                }),
                catchError(() => of<[string, RowBadge]>([orderId, { status: 'error', lineageStatus: null, title: 'cdm-service error' }]))
            ), CdmHomeComponent.BADGE_CONCURRENCY)
        ).subscribe(([orderId, badge]) => (this.orderBadges = { ...this.orderBadges, [orderId]: badge })));
    }

    private loadTradeBadges(tradeIds: string[]): void {
        this.scopeSubs.push(from(tradeIds).pipe(
            mergeMap((tradeId) => this.cdm.tradeLineage(tradeId).pipe(
                map((result): [string, RowBadge] => {
                    if (result.status === 'pending') {
                        return [tradeId, { status: 'pending', lineageStatus: null, title: 'CDM record is being built' }];
                    }
                    const lineage = result.data;
                    // the trade state, then the two steps of the workflow that produced it
                    const results: (CdmValidation | null)[] = [
                        lineage.tradeState?.validation ?? null,
                        lineage.producedBy?.proposed?.validation ?? null,
                        lineage.producedBy?.accepted?.validation ?? null
                    ];
                    return [tradeId, this.badge(results, lineage.producedBy?.kind ?? 'unknown', [])];
                }),
                catchError(() => of<[string, RowBadge]>([tradeId, { status: 'error', lineageStatus: null, title: 'cdm-service error' }]))
            ), CdmHomeComponent.BADGE_CONCURRENCY)
        ).subscribe(([tradeId, badge]) => (this.tradeBadges = { ...this.tradeBadges, [tradeId]: badge })));
    }

    private badge(results: (CdmValidation | null)[], lineageStatus: string | null,
                  failures: CdmLifecycleFailure[]): RowBadge {
        const worst = worstValidation(results);
        const count = results.filter(Boolean).length;
        const failureText = failures.map((failure) => `${failure.stage}: ${failure.message}`).join('; ');
        if (!worst && failures.length) {
            // Nothing was mapped and nothing will be: the record is not "being built", it failed.
            return { status: 'FAILED', lineageStatus: 'not mapped', title: `CDM mapping failed (${failureText})` };
        }
        const messages = worst?.messages?.length ? `: ${worst.messages.join('; ')}` : '';
        return {
            status: worst?.status ?? 'unknown',
            lineageStatus,
            title: `${count} CDM object(s) validated, worst ${worst?.status ?? 'n/a'}${messages}`
                + (failures.length ? `; ${failures.length} lifecycle failure(s): ${failureText}` : '')
        };
    }

    /** Lineage page of a failure's record (cdm:order:<id> or cdm:trade:<id>), or null for other refs. */
    failureLink(cdmRef: string | null | undefined): string[] | null {
        const match = /^cdm:(order|trade):(.+)$/.exec(cdmRef ?? '');
        return match ? cdmViewPath(match[1] as 'order' | 'trade', match[2], cdmRef) : null;
    }

    private epoch(value: string | Date | undefined): number {
        const ts = value ? new Date(value).getTime() : 0;
        return Number.isFinite(ts) ? ts : 0;
    }
}
