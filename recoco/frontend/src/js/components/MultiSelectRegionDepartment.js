document.addEventListener('alpine:init', () => {
  Alpine.data('MultiSelectRegionDepartment', (obj) => ({
    displayRegions: obj.displayRegions || false,
    elementId: obj.elementId || 'select-list',
    objectsToSelect: obj.objectsToSelect || [],
    regions: [],
    options: [],
    selected: obj.selected || [],
    selectedElms: [],
    show: false,
    search: '',
    open() {
      this.show = true;
    },
    close() {
      this.show = false;
    },
    toggle() {
      this.show = !this.show;
    },
    isOpen() {
      return this.show === true;
    },
    init() {
      this.buildOptions();
      // searching for the given value
      this.$watch('search', (e) => {
        if (this.displayRegions) {
          document.querySelectorAll('.department-item').forEach((dep) => {
            let reg = new RegExp(this.search, 'gi');
            if (dep.innerText.match(reg)) {
              dep.classList.remove('d-none');
            } else {
              dep.classList.add('d-none');
            }
          });
          const regionHeaders = document.querySelectorAll('.region-header');
          regionHeaders.forEach((region) => {
            const departmentItem =
              region.parentElement.querySelectorAll('.department-item');
            const departmentItemHide = region.parentElement.querySelectorAll(
              '.department-item.d-none'
            );
            if (departmentItem.length == departmentItemHide.length) {
              region.classList.add('d-none');
            } else region.classList.remove('d-none');
          });
        } else {
          const options =
            document.getElementById(this.elementId)?.options || [];
          Object.values(options)
            .filter((el) => {
              let reg = new RegExp(this.search, 'gi');
              return el.dataset.search.match(reg);
            })
            .forEach((el) => {
              let newel = {
                value: el.value,
                text: el.innerText,
                search: el.dataset.search,
                selected: this.selected.includes(el.value),
              };
              this.options.push(newel);
            });
        }
      });
    },
    buildOptions() {
      const data = this.objectsToSelect;
      if (this.displayRegions) {
        this.regions = data || [];
        this.options = [];
        this.regions.forEach((region) => {
          region.admin_units_1.forEach((dep) => {
            this.options.push({
              value: dep.code,
              text: `(${dep.code}) ${dep.name}`,
              search: `(${dep.code}) ${dep.name}`,
              selected: this.selected.includes(dep.code),
              region: region.name,
            });
          });
        });
        this.selectedElms = this.options.filter((opt) => opt.selected);
      } else {
        this.options = [];
        data.forEach((item) => {
          const newItem = {
            value: item.code,
            text: `(${item.code}) ${item.name}`,
            search: `(${item.code}) ${item.name}`,
            selected: this.selected.includes(item.code),
          };
          this.options.push(newItem);
          if (newItem.selected) {
            this.selectedElms.push(newItem);
          }
        });
      }
    },
    clear() {
      this.search = '';
    },
    deselect() {
      setTimeout(() => {
        this.selected = [];
        this.selectedElms = [];
        Object.keys(this.options).forEach((key) => {
          this.options[key].selected = false;
        });
      }, 100);
    },
    select(index, event) {
      if (!this.options[index].selected) {
        this.options[index].selected = true;
        this.options[index].element = event ? event.target : null;
        this.selected.push(this.options[index].value);
        this.selectedElms.push(this.options[index]);
      } else {
        this.selected.splice(
          this.selected.lastIndexOf(this.options[index].value),
          1
        );
        this.options[index].selected = false;
        Object.keys(this.selectedElms).forEach((key) => {
          if (this.selectedElms[key].value == this.options[index].value) {
            setTimeout(() => {
              this.selectedElms.splice(key, 1);
            }, 100);
          }
        });
      }
      this.$dispatch('set-departments', this.selected);
    },
    remove(index, option) {
      this.selectedElms.splice(index, 1);
      Object.keys(this.selected).forEach((skey) => {
        if (this.selected[skey] == option.value) {
          this.selected.splice(skey, 1);
        }
      });
      Object.keys(this.options).forEach((key) => {
        if (this.options[key].value == option.value) {
          this.options[key].selected = false;
        }
      });
      this.$dispatch('set-departments', this.selected);
    },
    selectedElements() {
      return this.options.filter((op) => op.selected === true);
    },
    selectedValues() {
      return this.options
        .filter((op) => op.selected === true)
        .map((el) => el.value);
    },
    resetSelectedDepartments() {
      this.selected = [];
      this.selectedElms = [];
      Object.keys(this.options).forEach((key) => {
        this.options[key].selected = false;
      });
    },
    // Region-specific methods
    handleRegionSelect(region) {
      if (!this.displayRegions) return;
      const allSelected = region.admin_units_1.every((dep) =>
        this.selected.includes(dep.code)
      );
      if (allSelected) {
        region.admin_units_1.forEach((dep) => {
          const idx = this.selected.indexOf(dep.code);
          if (idx !== -1) this.selected.splice(idx, 1);
        });
      } else {
        region.admin_units_1.forEach((dep) => {
          if (!this.selected.includes(dep.code)) {
            this.selected.push(dep.code);
          }
        });
      }
      this.options.forEach((opt) => {
        if (opt.region == region.name) {
          opt.selected = !opt.selected;
        }
      });
      this.selectedElms = this.options.filter((opt) =>
        this.selected.includes(opt.value)
      );
      this.$dispatch('set-departments', this.selected);
    },
    isRegionSelected(region) {
      if (!this.displayRegions) return false;
      return region.admin_units_1.every((dep) =>
        this.selected.includes(dep.code)
      );
    },
    handleDepartmentSelect(dep) {
      const idx = this.selected.indexOf(dep.code);
      if (idx === -1) {
        this.selected.push(dep.code);
      } else {
        this.selected.splice(idx, 1);
      }
      this.options.forEach((opt) => {
        if (opt.value == dep.code) {
          opt.selected = !opt.selected;
        }
      });
      this.selectedElms = this.options.filter((opt) =>
        this.selected.includes(opt.value)
      );
      this.$dispatch('set-departments', this.selected);
    },
    isDepartmentSelected(dep) {
      return this.selected.includes(dep.code);
    },
  }));
});
