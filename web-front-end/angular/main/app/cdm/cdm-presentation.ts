import { CdmValidation } from './cdm.service';

/**
 * Pure helpers that read the bits of FINOS CDM (Rosetta JSON) the CDM view displays. The Rune
 * serialiser writes a single-element list either as an array or as the element itself, so every
 * list access goes through {@link first}.
 */

export const ACCOUNT_ID_SCHEME = 'https://traderx.finos.org/account-id';
export const LOGON_ID_SCHEME = 'https://traderx.finos.org/logon-id';
export const DEMO_IDENTIFIER_SCHEME = 'https://traderx.finos.org/demo-identifier';
export const VENUE_KEY = 'traderx-matching-engine';

export function first(value: any): any {
    if (Array.isArray(value)) {
        return value.length > 0 ? value[0] : undefined;
    }
    return value ?? undefined;
}

export function asList(value: any): any[] {
    if (value == null) {
        return [];
    }
    return Array.isArray(value) ? value : [value];
}

/** Unwraps Rune `FieldWithMeta` / `ReferenceWithMeta` value holders (`{value: ...}`). */
export function unwrap(value: any): any {
    let current = value;
    while (current && typeof current === 'object' && !Array.isArray(current) && 'value' in current
        && Object.keys(current).every((key) => key === 'value' || key === 'meta')) {
        current = current.value;
    }
    return current;
}

export function toNumber(value: any): number | null {
    if (value == null || value === '') {
        return null;
    }
    const numeric = Number(value);
    return Number.isFinite(numeric) ? numeric : null;
}

/** The first value found under any object of `root` that `pick` accepts (depth-first). */
export function deepFind<T>(root: any, pick: (node: any) => T | undefined): T | undefined {
    const stack: any[] = [root];
    const seen = new Set<any>();
    while (stack.length > 0) {
        const node = stack.pop();
        if (!node || typeof node !== 'object' || seen.has(node)) {
            continue;
        }
        seen.add(node);
        const found = pick(node);
        if (found !== undefined) {
            return found;
        }
        const children = Array.isArray(node) ? node : Object.values(node);
        for (let i = children.length - 1; i >= 0; i--) {
            stack.push(children[i]);
        }
    }
    return undefined;
}

/** The TraderX account id of the first Party carrying an account-id identifier. */
export function findAccountId(root: any): number | undefined {
    return deepFind(root, (node) => {
        if (!node.partyId) {
            return undefined;
        }
        for (const partyId of asList(node.partyId)) {
            const identifier = partyId?.identifier;
            if (identifier?.meta?.scheme === ACCOUNT_ID_SCHEME) {
                const id = toNumber(identifier.value);
                return id == null ? undefined : id;
            }
        }
        return undefined;
    });
}

/** The ticker: the first `ExchangeCode` asset identifier. */
export function findTicker(root: any): string | undefined {
    return deepFind(root, (node) => {
        if (node.identifierType === 'ExchangeCode' && node.identifier?.value) {
            return String(node.identifier.value);
        }
        return undefined;
    });
}

export interface PartyIdentifierView {
    value: string;
    scheme: string | null;
}

export interface PersonView {
    key: string | null;
    name: string;
    logonId: string | null;
    email: string | null;
    roles: string[];
    identifiers: PartyIdentifierView[];
}

export interface PartyView {
    name: string | null;
    externalKey: string | null;
    identifiers: PartyIdentifierView[];
    persons: PersonView[];
    /** Key of the TraderX subsidiary servicing an account party (CDM Account.servicingParty), if any. */
    servicingEntity: string | null;
}

/** CDM Party → display model (identifiers, related persons with their roles). */
export function partyView(party: any): PartyView | null {
    if (!party || typeof party !== 'object') {
        return null;
    }
    const rolesByPerson = new Map<string, string[]>();
    for (const personRole of asList(party.personRole)) {
        const key = personRole?.personReference?.externalReference ?? personRole?.personReference?.globalReference;
        if (!key) {
            continue;
        }
        const roles = asList(personRole.role).map((role) => String(unwrap(role))).filter(Boolean);
        rolesByPerson.set(key, [...(rolesByPerson.get(key) ?? []), ...roles]);
    }
    const persons: PersonView[] = asList(party.person).map((person) => {
        const identifiers = asList(person?.personId).map((personId) => {
            const identifier = unwrap(personId)?.identifier ?? personId?.identifier;
            return {
                value: String(identifier?.value ?? ''),
                scheme: identifier?.meta?.scheme ?? (unwrap(personId)?.identifierType ?? null)
            };
        }).filter((identifier) => identifier.value);
        const key = person?.meta?.externalKey ?? null;
        const logonId = identifiers.find((identifier) => identifier.scheme === LOGON_ID_SCHEME)?.value ?? key;
        const name = [person?.firstName, person?.surname].filter(Boolean).join(' ') || logonId || 'unnamed person';
        return {
            key,
            name,
            logonId,
            email: first(person?.contactInformation?.email) ?? null,
            roles: key ? rolesByPerson.get(key) ?? [] : [],
            identifiers
        };
    });
    return {
        name: unwrap(party.name) ?? null,
        externalKey: party.meta?.externalKey ?? null,
        identifiers: asList(party.partyId).map((partyId) => ({
            value: String(partyId?.identifier?.value ?? ''),
            scheme: partyId?.identifier?.meta?.scheme ?? null
        })).filter((identifier) => identifier.value),
        persons,
        servicingEntity: party.account?.servicingParty?.externalReference ?? null
    };
}

export interface SecurityIdentifierView {
    type: string;
    value: string;
    scheme: string | null;
    demo: boolean;
}

export interface SecurityView {
    ticker: string | null;
    assetType: string | null;
    securityType: string | null;
    equityType: string | null;
    identifiers: SecurityIdentifierView[];
}

/** CDM Security → display model. ISIN and FIGI are synthetic in TraderX and flagged `demo`. */
export function securityView(security: any): SecurityView | null {
    if (!security || typeof security !== 'object') {
        return null;
    }
    const identifiers = asList(security.identifier).map((assetIdentifier) => {
        const type = String(assetIdentifier?.identifierType ?? 'Other');
        const scheme = assetIdentifier?.identifier?.meta?.scheme ?? null;
        return {
            type,
            value: String(assetIdentifier?.identifier?.value ?? ''),
            scheme,
            demo: type === 'ISIN' || type === 'FIGI' || scheme === DEMO_IDENTIFIER_SCHEME
        };
    }).filter((identifier) => identifier.value);
    return {
        ticker: identifiers.find((identifier) => identifier.type === 'ExchangeCode')?.value ?? null,
        assetType: security.assetType ?? null,
        securityType: security.securityType ?? null,
        equityType: security.equityType?.equityType ?? null,
        identifiers
    };
}

const VALIDATION_RANK: { [status: string]: number } = { VALID: 0, NOT_QUALIFIED: 1, INVALID: 2 };

/** The worst of several validation results (INVALID > NOT_QUALIFIED > VALID); null if none. */
export function worstValidation(results: (CdmValidation | null | undefined)[]): CdmValidation | null {
    let worst: CdmValidation | null = null;
    for (const result of results) {
        if (!result) {
            continue;
        }
        if (!worst || (VALIDATION_RANK[result.status] ?? 3) > (VALIDATION_RANK[worst.status] ?? 3)) {
            worst = result;
        }
    }
    return worst;
}

export function badgeClass(status: string | null | undefined): string {
    switch (status) {
        case 'VALID':
            return 'cdm-badge cdm-badge-valid';
        case 'INVALID':
        case 'FAILED': // lifecycle mapping failed: nothing stored for the record
            return 'cdm-badge cdm-badge-invalid';
        case 'NOT_QUALIFIED':
            return 'cdm-badge cdm-badge-not-qualified';
        case 'pending':
            return 'cdm-badge cdm-badge-pending';
        default:
            return 'cdm-badge cdm-badge-unknown';
    }
}

export function formatQuantity(value: number | null | undefined): string {
    if (value == null) {
        return '-';
    }
    return new Intl.NumberFormat('en-US', { maximumFractionDigits: 0 }).format(value);
}

export function formatPrice(value: number | null | undefined): string {
    if (value == null) {
        return '-';
    }
    return new Intl.NumberFormat('en-US', {
        style: 'currency',
        currency: 'USD',
        minimumFractionDigits: 3,
        maximumFractionDigits: 3
    }).format(value);
}

/** An ISO time, or null for a missing or unparseable one (cdm-service may send the string "null"). */
export function isoTimeOrNull(value: string | null | undefined): string | null {
    if (value == null || value === '' || value === 'null') {
        return null;
    }
    return Number.isFinite(new Date(value).getTime()) ? value : null;
}

/** The order / trade id of a `cdm:<kind>:<key>` ref, if it is of that kind. */
export function refKey(cdmRef: string | null | undefined, kind: string): string | null {
    const prefix = `cdm:${kind}:`;
    return cdmRef && cdmRef.startsWith(prefix) ? cdmRef.substring(prefix.length) : null;
}

/** Router path of the CDM view for an order or trade row; prefers the row's own `cdmRef`. */
export function cdmViewPath(kind: 'order' | 'trade', id: string, cdmRef?: string | null): string[] {
    const key = refKey(cdmRef, kind) ?? id;
    return ['/cdm', kind, key];
}
