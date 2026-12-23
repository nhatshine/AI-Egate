import { createRoot } from 'react-dom/client';
import AdminDashboard from './admin/AdminDashboard';
import { createAdminHttpSource } from './admin/httpSource';
import './styles/global.css';

const root = document.getElementById('root');
if (!root) throw new Error('Không tìm thấy phần tử khởi tạo Admin.');
// Separate production entry: one initial read, no fixture import or Kiosk entry.
createRoot(root).render(<AdminDashboard source={createAdminHttpSource()} />);
