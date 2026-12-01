// Parking Management System 2 - Core Client Script
document.addEventListener('DOMContentLoaded', () => {
  if ('serviceWorker' in navigator) {
    window.addEventListener('load', () => {
      navigator.serviceWorker.register('/sw.js').catch(() => {});
    });
  }

  document.querySelectorAll('.flash-alert').forEach((alert) => {
    setTimeout(() => {
      alert.style.transition = 'opacity 0.4s ease, transform 0.4s ease';
      alert.style.opacity = '0';
      alert.style.transform = 'translateY(-10px)';
      setTimeout(() => alert.remove(), 400);
    }, 4500);
  });
});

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

async function openSlotDrawer(slotId) {
  const drawer = document.getElementById('slot-detail-drawer');
  const body = document.getElementById('slot-drawer-body');
  if (!drawer || !body) return;

  drawer.classList.remove('hidden');
  drawer.classList.add('flex');
  body.innerHTML = '<div class="py-12 text-center text-xs text-slate-400">Loading slot details...</div>';

  try {
    const res = await fetch(`/api/slots/${slotId}`);
    const data = await res.json();
    if (!res.ok) {
      body.innerHTML = `<div class="p-4 bg-rose-50 text-rose-700 rounded-xl text-xs">${data.error || 'Failed to load slot'}</div>`;
      return;
    }
    renderSlotDrawer(data);
  } catch (err) {
    body.innerHTML = `<div class="p-4 bg-rose-50 text-rose-700 rounded-xl text-xs">Network error loading slot details.</div>`;
  }
}

function closeSlotDrawer() {
  const drawer = document.getElementById('slot-detail-drawer');
  if (drawer) {
    drawer.classList.add('hidden');
    drawer.classList.remove('flex');
  }
}

function renderSlotDrawer(data) {
  const slot = data.slot;
  const sess = data.active_session;
  const history = data.history || [];
  const role = document.body.dataset.userRole || 'customer';
  const isOps = ['owner', 'general_manager', 'admin', 'parking_manager', 'floor_supervisor', 'gate_operator', 'security_guard', 'staff'].includes(role);

  const badgeColors = {
    available: 'bg-emerald-100 text-emerald-800',
    assigned: 'bg-sky-100 text-sky-800',
    occupied: 'bg-rose-100 text-rose-800',
    reserved: 'bg-amber-100 text-amber-800',
    unavailable: 'bg-slate-200 text-slate-700',
    maintenance: 'bg-orange-100 text-orange-800',
  };

  let html = `
    <div class="space-y-4">
      <div class="flex items-center justify-between p-4 rounded-2xl bg-slate-50 border border-slate-200">
        <div>
          <span class="text-[11px] font-bold uppercase tracking-wider text-slate-400">${slot.floor_name} &bull; Section ${slot.section}</span>
          <h3 class="text-2xl font-black text-slate-900">Slot ${slot.slot_code}</h3>
          <p class="text-[11px] text-slate-500 mt-0.5">Supports: <strong>${slot.supported_vehicle_types}</strong></p>
        </div>
        <span class="px-3 py-1 rounded-full text-xs font-bold uppercase ${badgeColors[slot.status] || 'bg-slate-100 text-slate-700'}">
          ${slot.status}
        </span>
      </div>

      <div class="grid grid-cols-2 gap-2 text-xs">
        <div class="p-3 rounded-xl bg-white border border-slate-200">
          <span class="text-slate-400 block text-[10px] uppercase font-bold">Reservation</span>
          <span class="font-semibold text-slate-800">${slot.reservation_status}</span>
        </div>
        <div class="p-3 rounded-xl bg-white border border-slate-200">
          <span class="text-slate-400 block text-[10px] uppercase font-bold">Physical Sensor</span>
          <span class="font-semibold ${slot.sensor_occupied ? 'text-rose-600' : 'text-emerald-600'}">
            ${slot.sensor_occupied ? 'Vehicle Detected' : 'Empty'}
          </span>
        </div>
      </div>
  `;

  if (slot.unavailable_reason) {
    html += `
      <div class="p-3 rounded-xl bg-amber-50 border border-amber-200 text-xs text-amber-800">
        <strong>Reason:</strong> ${slot.unavailable_reason}
      </div>
    `;
  }

  if (sess && !sess.private) {
    html += `
      <div class="p-4 rounded-2xl bg-white border border-slate-200 space-y-2 text-xs">
        <div class="flex items-center justify-between border-b border-slate-100 pb-2">
          <span class="font-bold text-slate-900 uppercase tracking-wider text-[11px]">Active Session #${sess.id}</span>
          <span class="px-2 py-0.5 rounded bg-slate-900 text-white font-mono font-bold">${sess.vehicle_plate}</span>
        </div>
        <div class="flex justify-between"><span class="text-slate-500">Vehicle Type:</span><span class="font-semibold">${sess.vehicle_type}</span></div>
        <div class="flex justify-between"><span class="text-slate-500">Customer / Owner:</span><span class="font-semibold">${sess.customer_name || sess.owner_name || 'Walk-in Guest'}</span></div>
        <div class="flex justify-between"><span class="text-slate-500">Allocation Status:</span><span class="font-bold uppercase text-blue-700">${sess.allocation_status}</span></div>
        <div class="flex justify-between"><span class="text-slate-500">Entry Time:</span><span>${sess.entry_time}</span></div>
        <div class="flex justify-between"><span class="text-slate-500">Expected Departure:</span><span>${sess.expected_departure || 'Open'}</span></div>
        <div class="flex justify-between"><span class="text-slate-500">Live Duration:</span><span class="font-bold">${sess.live_duration_minutes} mins</span></div>
        <div class="flex justify-between"><span class="text-slate-500">Estimated Charges:</span><span class="font-bold text-slate-900">${sess.live_estimated_charge}</span></div>
        <div class="flex justify-between"><span class="text-slate-500">Paid Amount:</span><span class="text-emerald-700 font-semibold">${sess.paid_amount || 0}</span></div>
        <div class="flex justify-between"><span class="text-slate-500">Pending Balance:</span><span class="text-rose-700 font-bold">${sess.pending_balance}</span></div>
        <div class="flex justify-between"><span class="text-slate-500">Payment Status:</span><span class="uppercase font-bold">${sess.payment_status}</span></div>
      </div>
    `;
  } else if (sess && sess.private) {
    html += `<div class="p-4 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-800">This slot is currently occupied by another customer.</div>`;
  }

  // Authorized Actions
  html += `<div class="space-y-2 pt-2 border-t border-slate-200">`;
  if (slot.status === 'available') {
    html += `
      <a href="/park?slot_id=${slot.id}" class="w-full py-2.5 bg-emerald-600 hover:bg-emerald-700 text-white font-bold rounded-xl text-xs flex items-center justify-center gap-1.5">
        Assign / Park Vehicle in ${slot.slot_code}
      </a>
    `;
    if (isOps) {
      html += `
        <form action="/slots/${slot.id}/toggle-status" method="POST" class="flex gap-2">
          <input type="hidden" name="action" value="make_maintenance">
          <input type="text" name="reason" placeholder="Maintenance reason..." class="flex-1 px-3 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs">
          <button type="submit" class="px-3 py-2 bg-orange-600 hover:bg-orange-700 text-white font-semibold rounded-xl text-xs">Maintenance</button>
        </form>
        <form action="/slots/${slot.id}/toggle-status" method="POST" class="flex gap-2">
          <input type="hidden" name="action" value="make_unavailable">
          <input type="text" name="reason" placeholder="Hold / unavailable reason..." class="flex-1 px-3 py-2 bg-slate-50 border border-slate-200 rounded-xl text-xs">
          <button type="submit" class="px-3 py-2 bg-slate-700 hover:bg-slate-800 text-white font-semibold rounded-xl text-xs">Mark Unavailable</button>
        </form>
      `;
    }
  } else if (sess && !sess.private) {
    if (isOps && sess.allocation_status !== 'arrived') {
      html += `
        <form action="/sessions/${sess.id}/confirm-arrival" method="POST">
          <button type="submit" class="w-full py-2.5 bg-sky-600 hover:bg-sky-700 text-white font-bold rounded-xl text-xs">
            Simulate Sensor Arrival (Mark Occupied)
          </button>
        </form>
      `;
    }
    html += `
      <form action="/exit/${sess.id}" method="POST" onsubmit="return confirm('Complete exit & collect payment for ${sess.vehicle_plate}?');">
        <button type="submit" class="w-full py-2.5 bg-rose-600 hover:bg-rose-700 text-white font-bold rounded-xl text-xs">
          Process Vehicle Exit & Release Slot
        </button>
      </form>
    `;
    if (isOps && sess.allocation_status !== 'arrived') {
      html += `
        <form action="/sessions/${sess.id}/cancel-allocation" method="POST">
          <input type="hidden" name="reason" value="Cancelled from slot panel">
          <button type="submit" class="w-full py-2 bg-slate-100 hover:bg-slate-200 text-slate-700 font-semibold rounded-xl text-xs">
            Cancel Allocation & Release Slot
          </button>
        </form>
      `;
    }
  } else if (isOps && (slot.status === 'unavailable' || slot.status === 'maintenance')) {
    html += `
      <form action="/slots/${slot.id}/toggle-status" method="POST">
        <input type="hidden" name="action" value="make_available">
        <button type="submit" class="w-full py-2.5 bg-emerald-600 hover:bg-emerald-700 text-white font-bold rounded-xl text-xs">
          Restore Slot to Available
        </button>
      </form>
    `;
  }
  html += `</div>`;

  if (history.length > 0) {
    html += `
      <div class="pt-3 border-t border-slate-200">
        <h4 class="text-[11px] font-bold uppercase tracking-wider text-slate-500 mb-2">Recent Slot History</h4>
        <div class="space-y-1.5">
          ${history.map(h => `
            <div class="p-2.5 rounded-xl bg-slate-50 border border-slate-100 text-[11px] flex justify-between items-center">
              <div>
                <span class="font-mono font-bold text-slate-900">${h.vehicle_plate}</span>
                <span class="text-slate-400 ml-1">${h.vehicle_type}</span>
                <div class="text-[10px] text-slate-400">${h.entry_time}</div>
              </div>
              <div class="text-right">
                <span class="font-bold text-slate-800">${h.estimated_charge || 0}</span>
                <div class="text-[10px] uppercase font-semibold ${h.status === 'active' ? 'text-rose-600' : 'text-emerald-600'}">${h.status}</div>
              </div>
            </div>
          `).join('')}
        </div>
      </div>
    `;
  }

  html += `</div>`;
  document.getElementById('slot-drawer-body').innerHTML = html;
}
