import Alpine from 'alpinejs';

export default Alpine.store('moreFilterBtn', {
  isAllFilterVisible: false,
    toggleAllFilterVisible () {
      this.isAllFilterVisible = !this.isAllFilterVisible;
    }
});
