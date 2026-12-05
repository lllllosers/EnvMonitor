export const waterCategories = ['地表水', '地下水']
export const preferredIndicators = ['氨氮', '亚硝酸盐氮', '总氮', '硫化物', '六价铬']

interface Field {
  key: string
  label: string
  max?: number
  required?: boolean
  kind?: 'water' | 'indicator' | 'indicators' | 'textarea'
}

interface Catalog {
  key: string
  label: string
  title: string
  fields: Field[]
  search: string
}

const notes: Field = { key: 'notes', label: '备注', max: 500, kind: 'textarea' }
const name: Field = { key: 'name', label: '名称', max: 160, required: true }
const code: Field = { key: 'code', label: '编号', max: 64, required: true }

export const catalogs: Catalog[] = [
  {
    key: 'sites', label: '监测点位', title: '监测点位', search: '按点位名称或编号搜索',
    fields: [
      { ...name, label: '点位名称' }, { ...code, label: '点位编号' },
      { key: 'category', label: '水样类别', kind: 'water', required: true }, notes,
    ],
  },
  {
    key: 'departments', label: '科室', title: '科室资料', search: '按科室名称搜索',
    fields: [{ ...name, label: '科室名称' }, notes],
  },
  {
    key: 'indicators', label: '检测指标', title: '检测指标', search: '按指标名称搜索',
    fields: [{ ...name, label: '指标名称' }, notes],
  },
  {
    key: 'methods', label: '检测方法', title: '检测方法与版本', search: '按方法名称、标准编号或版本搜索',
    fields: [
      { ...name, label: '方法名称' }, { key: 'indicator_id', label: '检测指标', kind: 'indicator', required: true },
      { key: 'standard_no', label: '标准编号', max: 100, required: true },
      { key: 'version', label: '版本标识', max: 60, required: true },
      { key: 'sample_category', label: '适用水样类别', kind: 'water' }, notes,
    ],
  },
  {
    key: 'bottles', label: '分瓶组合', title: '常用分瓶组合', search: '按组合名称搜索',
    fields: [{ ...name, label: '组合名称' }, { key: 'indicator_ids', label: '检测指标', kind: 'indicators', required: true }, notes],
  },
  {
    key: 'equipment', label: '仪器设备', title: '仪器设备台账', search: '按设备名称、编号、型号或类别搜索',
    fields: [
      { ...name, label: '设备名称' }, { ...code, label: '设备管理编号' },
      { key: 'model', label: '设备型号', max: 100, required: true },
      { key: 'category', label: '设备类别', max: 100, required: true },
      { key: 'manufacturer', label: '生产厂家', max: 100 }, { key: 'serial_no', label: '出厂序列号', max: 100 },
      { key: 'location', label: '存放位置', max: 100 }, notes,
    ],
  },
]

export interface ReferenceRecord {
  id: string
  active: boolean
  name: string
  notes: string
  [field: string]: string | boolean | string[]
}

export interface Profile {
  full_name: string
  personnel_no: string
  position: string
  department_id: string | null
  favorite_indicator_ids: string[]
}

export function recordLabel(row: ReferenceRecord) {
  return row.active ? row.name : row.name + '（已停用）'
}
