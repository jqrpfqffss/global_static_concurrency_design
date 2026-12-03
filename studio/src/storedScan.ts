/** Browser hints are usable only for archives published in the active data directory. */
type DataIdentity = { data_root: string; device_id?: string; cache_scope?:string }
type ScanEntry = { scan_id: string }
type Preferences = Pick<Storage, 'getItem' | 'setItem'>

function directoryKey(identity: DataIdentity) {
  return 'ecra-scan-directory:' + JSON.stringify([identity.cache_scope || identity.device_id || '',identity.cache_scope?'':identity.data_root])
}

function deviceKey(identity: DataIdentity) {
  return 'ecra-scan-device:' + identity.device_id
}

export function restoreStoredScan(storage: Preferences, identity: DataIdentity, catalog: ScanEntry[]): string {
  const stored = storage.getItem(directoryKey(identity))
    ?? (identity.device_id ? storage.getItem(deviceKey(identity)) : null)
    ?? storage.getItem('ecra-scan')
  return stored && catalog.some(row => row.scan_id === stored) ? stored : ''
}

export function rememberStoredScan(storage: Preferences, identity: DataIdentity, scan: string) {
  storage.setItem(directoryKey(identity), scan)
  // A complete workspace copy can carry its device declaration to another path.
  if (scan && identity.device_id) storage.setItem(deviceKey(identity), scan)
}
