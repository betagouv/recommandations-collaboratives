import Alpine from 'alpinejs';
import api, { adminUnits0Url, adminUnits1Url } from '../utils/api';

Alpine.data(
  'DepartmentsSelector',
  (
    {
      listZone,
      selectAll,
      filterByRegions,
      selectedDepartments,
      userDepartments,
    } = {
      selectAll: true,
    }
  ) => {
    return {
      open: false,
      allDepartments: [],
      territorySelectAll: true,
      myDepartmentsActive: false,
      userDepartments: userDepartments || [],
      regions: listZone,
      label: '',
      get adminUnit1() {
        return this.$store.djangoData.countryConfig?.admin_unit_1;
      },
      async init() {
        this.label = `Sélectionner les ${this.adminUnit1?.label.toLowerCase()}s`;
        try {
          if (!listZone && filterByRegions) {
            this.regions = (await api.get(adminUnits0Url())).data.map((region) => {
              return { ...region, active: false };
            });
          }
          if (selectedDepartments) {
            this.initSelectedDepartments();
          }
          this.allDepartments = await api.get(adminUnits1Url()).then((response) => response.data);
        } catch (error) {
          throw new Error('Error fetching regions or departments', error);
        }

        if (selectAll) {
          this.handleTerritorySelectAll(selectAll, { init: true });
        }

        this.handleSelectorPlaceholder(selectedDepartments);

        this.updateMyDepartmentsActive();
      },
      initSelectedDepartments() {
        if (this.regions) {
          this.regions = this.regions.map((region) => {
            return {
              ...region,
              admin_units_1: region.admin_units_1.map((department) => ({
                ...department,
                active: selectedDepartments.includes(department.code),
              })),
            };
          });
          this.regions.forEach((region) => {
            region.active =
              region.admin_units_1.length ===
              region.admin_units_1.filter((department) => department.active)
                .length;
          });
          this.territorySelectAll =
            this.regions.filter((region) => region.active).length ===
            this.regions.length;
        } else {
          this.departments = this.departments.map((department) => {
            return {
              ...department,
              active: selectedDepartments.includes(department.code),
            };
          });
        }
      },
      updateMyDepartmentsActive() {
        if (!this.userDepartments || !this.userDepartments.length) {
          this.myDepartmentsActive = false;
          return;
        }
        let activeCodes;
        if (this.regions) {
          activeCodes = this.extractDepartmentFromSelectedRegions(this.regions);
        } else if (this.departments) {
          activeCodes = this.departments
            .filter((d) => d.active)
            .map((d) => d.code);
        } else {
          this.myDepartmentsActive = false;
          return;
        }
        this.myDepartmentsActive =
          activeCodes.length === this.userDepartments.length &&
          this.userDepartments.every((code) => activeCodes.includes(code));
      },
      handleMyDepartments() {
        if (!this.userDepartments || !this.userDepartments.length) return;

        const willActivate = !this.myDepartmentsActive;

        if (this.regions) {
          this.regions = this.regions.map((region) => ({
            ...region,
            admin_units_1: region.admin_units_1.map((department) => ({
              ...department,
              active: willActivate
                ? this.userDepartments.includes(department.code)
                : false,
            })),
            active: willActivate
              ? region.admin_units_1.every((d) =>
                  this.userDepartments.includes(d.code)
                )
              : false,
          }));
          this.territorySelectAll = this.regions.every((r) => r.active);
          this.$dispatch(
            'selected-departments',
            this.extractDepartmentFromSelectedRegions(this.regions)
          );
          this.handleSelectorPlaceholder(
            this.extractDepartmentFromSelectedRegions(this.regions)
          );
        } else if (this.departments) {
          this.departments = this.departments.map((department) => ({
            ...department,
            active: willActivate
              ? this.userDepartments.includes(department.code)
              : false,
          }));
          this.territorySelectAll = this.departments.every((d) => d.active);
          this.$dispatch('selected-departments', this.departments);
          this.handleSelectorPlaceholder(this.departments);
        }

        this.myDepartmentsActive = willActivate;
      },
      handleTerritorySelectAll(
        selectAll = !this.territorySelectAll,
        { init = false } = {}
      ) {
        this.territorySelectAll = selectAll;

        this.regions = this.regions.map((region) => ({
          ...region,
          active: this.territorySelectAll,
          admin_units_1: region.admin_units_1.map((department) => ({
            ...department,
            active: this.territorySelectAll,
          })),
        }));
        if (!init) {
          this.$dispatch('is-select-all-departments', this.territorySelectAll);
          this.$dispatch(
            'selected-departments',
            this.extractDepartmentFromSelectedRegions(this.regions)
          );
          this.handleSelectorPlaceholder(
            this.extractDepartmentFromSelectedRegions(this.regions)
          );
        }
        this.updateMyDepartmentsActive();
      },
      handleRegionFilter(selectedRegion) {
        this.regions = this.regions.map((region) => {
          if (region.code === selectedRegion.code) {
            region.active = !region.active;
            region.admin_units_1 = region.admin_units_1.map((department) => ({
              ...department,
              active: region.active,
            }));
          }

          return region;
        });

        this.territorySelectAll =
          this.regions.filter((region) => region.active).length ===
          this.regions.length;
        this.$dispatch(
          'selected-departments',
          this.extractDepartmentFromSelectedRegions(this.regions)
        );
        this.handleSelectorPlaceholder(
          this.extractDepartmentFromSelectedRegions(this.regions)
        );
        this.updateMyDepartmentsActive();
      },
      handleDepartmentFilter(selectedDepartment) {
        this.regions = this.regions.map((region) => ({
          ...region,
          admin_units_1: region.admin_units_1.map((department) => {
            if (department.code === selectedDepartment.code) {
              department.active = !department.active;
            }

            return department;
          }),
          active:
            region.admin_units_1.length ===
            region.admin_units_1.filter((department) => department.active).length,
        }));

        this.territorySelectAll =
          this.regions.filter((region) => region.active).length ===
          this.regions.length;

        this.$dispatch(
          'selected-departments',
          this.extractDepartmentFromSelectedRegions(this.regions)
        );
        this.handleSelectorPlaceholder(
          this.extractDepartmentFromSelectedRegions(this.regions)
        );
        this.updateMyDepartmentsActive();
      },
      extractDepartmentFromSelectedRegions(regions) {
        const extractedDepartements = regions
          .flatMap((region) =>
            region.admin_units_1.map(
              (department) => department.active && department.code
            )
          )
          .filter((department) => department);
        return extractedDepartements;
      },
      handleTerritorySelectAllDepartements() {
        this.territorySelectAll = !this.territorySelectAll;

        this.departments = this.departments.map((department) => ({
          ...department,
          active: this.territorySelectAll,
        }));
        this.$dispatch('selected-departments', this.departments);
        this.handleSelectorPlaceholder(this.departments);
        this.updateMyDepartmentsActive();
      },
      handleTerritoryFilter(selectedDepartment, isInit = false) {
        this.departments = this.departments.map((department) => {
          if (department.code === selectedDepartment.code) {
            department.active = !department.active;
          }

          return department;
        });

        this.territorySelectAll =
          this.departments.filter((department) => department.active).length ===
          this.departments.length;

        this.$dispatch('selected-departments', this.departments);
        this.handleSelectorPlaceholder(this.departments);
        this.updateMyDepartmentsActive();
      },
      handleSelectorPlaceholder(checkedDepartments = []) {
        if (checkedDepartments) {
          if (checkedDepartments.length === 0) {
            this.label = `${this.adminUnit1?.none_label}`;
          } else if (checkedDepartments.length === 1) {
            const departmentName = this.allDepartments.find(x => x.code === checkedDepartments[0])?.name;
            this.label = departmentName
              ? `${checkedDepartments[0]} - ${departmentName}`
              : checkedDepartments[0];
          } else if (checkedDepartments.length === this.allDepartments.length) {
            this.label = this.adminUnit1?.all_label;
          } else if (checkedDepartments.length > 1) {
            this.label = `${checkedDepartments.length} ${this.adminUnit1?.label.toLowerCase()}s sélectionnés`;
          } else {
            this.label = this.adminUnit1?.mine_label;
          }
        }
        else {
          this.label = this.adminUnit1?.all_label;
        }
        this.$dispatch('displayed-label', this.label);
      },
      resetSelection() {
        this.open = false;
        if (selectAll) {
          this.handleTerritorySelectAll(true);
        } else if (selectedDepartments) {
          this.initSelectedDepartments();
          const codes = this.extractDepartmentFromSelectedRegions(this.regions);
          this.$dispatch('selected-departments', codes);
          this.handleSelectorPlaceholder(codes);
        } else {
          this.handleTerritorySelectAll(false);
        }
        this.updateMyDepartmentsActive();
      }
    };
  }
);
