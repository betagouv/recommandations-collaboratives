import Alpine from 'alpinejs';
import api, { adminUnits0Url } from '../utils/api';

Alpine.data(
  'RegionDepartmentPreparer',
  ({ selectedDepartments = [] } = {}) => ({
    objectsToSelect: [],
    selectedDepartments,
    async init() {
      try {
        const regions = (await api.get(adminUnits0Url())).data;
        this.objectsToSelect = [...regions]; // Force new array reference for Alpine reactivity
      } catch (error) {
        throw new Error('Error fetching regions', error);
      }
    },
  })
);
