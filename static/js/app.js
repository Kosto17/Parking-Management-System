// ParkingPro Core Client Script
document.addEventListener('DOMContentLoaded', () => {
  // 1. Register PWA Service Worker
  if ('serviceWorker' in navigator) {
    window.addEventListener('load', () => {
      navigator.serviceWorker.register('/sw.js')
        .then((reg) => console.log('Service Worker registered with scope:', reg.scope))
        .catch((err) => console.log('Service Worker registration failed:', err));
    });
  }

  // 2. Handle PWA Installation Prompt
  let deferredPrompt;
  const pwaBanner = document.getElementById('pwa-install-prompt');
  const installBtn = document.getElementById('pwa-install-btn');
  const dismissBtn = document.getElementById('pwa-dismiss-btn');

  window.addEventListener('beforeinstallprompt', (e) => {
    e.preventDefault();
    deferredPrompt = e;
    if (pwaBanner && !sessionStorage.getItem('pwa_dismissed')) {
      pwaBanner.classList.remove('hidden');
    }
  });

  if (installBtn) {
    installBtn.addEventListener('click', async () => {
      if (deferredPrompt) {
        deferredPrompt.prompt();
        const { outcome } = await deferredPrompt.userChoice;
        console.log(`User response to install prompt: ${outcome}`);
        deferredPrompt = null;
        if (pwaBanner) pwaBanner.classList.add('hidden');
      }
    });
  }

  if (dismissBtn) {
    dismissBtn.addEventListener('click', () => {
      if (pwaBanner) pwaBanner.classList.add('hidden');
      sessionStorage.setItem('pwa_dismissed', '1');
    });
  }

  // 3. Auto-dismiss flash messages
  const alerts = document.querySelectorAll('.flash-alert');
  alerts.forEach((alert) => {
    setTimeout(() => {
      alert.style.transition = 'opacity 0.4s ease, transform 0.4s ease';
      alert.style.opacity = '0';
      alert.style.transform = 'translateY(-10px)';
      setTimeout(() => alert.remove(), 400);
    }, 4500);
  });
});

// Modal Helpers
function openModal(modalId) {
  const modal = document.getElementById(modalId);
  if (modal) {
    modal.classList.remove('hidden');
    modal.classList.add('flex');
    document.body.style.overflow = 'hidden';
  }
}

function closeModal(modalId) {
  const modal = document.getElementById(modalId);
  if (modal) {
    modal.classList.add('hidden');
    modal.classList.remove('flex');
    document.body.style.overflow = '';
  }
}

// Slot Interactive Click Handler
function handleSlotClick(slotId, slotCode, status, plate, vehicleType, entryTime, reason) {
  const userRole = document.body.dataset.userRole || 'user';
  
  if (status === 'available') {
    // If available, show quick park modal or redirect
    const parkModal = document.getElementById('quick-park-modal');
    if (parkModal) {
      document.getElementById('modal-slot-id').value = slotId;
      document.getElementById('modal-slot-title').innerText = `Reserve ${slotCode}`;
      openModal('quick-park-modal');
    } else {
      window.location.href = `/park?slot_id=${slotId}`;
    }
  } else if (status === 'occupied') {
    // Show occupied details
    const occupiedModal = document.getElementById('occupied-details-modal');
    if (occupiedModal) {
      document.getElementById('occupied-slot-code').innerText = slotCode;
      document.getElementById('occupied-plate').innerText = plate || 'N/A';
      document.getElementById('occupied-type').innerText = vehicleType || 'Standard Vehicle';
      document.getElementById('occupied-time').innerText = entryTime || 'Recently';
      openModal('occupied-details-modal');
    }
  } else if (status === 'unavailable') {
    // Show maintenance details
    const maintModal = document.getElementById('maint-details-modal');
    if (maintModal) {
      document.getElementById('maint-slot-code').innerText = slotCode;
      document.getElementById('maint-reason').innerText = reason || 'Maintenance / Technical inspection';
      const restoreForm = document.getElementById('maint-restore-form');
      if (restoreForm) {
        restoreForm.action = `/slots/${slotId}/toggle-status`;
      }
      openModal('maint-details-modal');
    }
  }
}
