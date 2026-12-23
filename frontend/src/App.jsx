import React, { useEffect, useState } from "react";
import axios from "axios";

axios.defaults.withCredentials = true;
import {
  BrowserRouter as Router,
  Routes,
  Route,
  Link,
  useLocation,
  Navigate,
  useNavigate,
  useSearchParams,
  Outlet,
} from "react-router-dom";
import {
  FileDiff,
  Settings,
  Layers,
  User,
  LayoutDashboard,
  Scale,
  TrendingUp,
  ClipboardList,
  BarChart3,
  ArrowRightLeft,
  FileText,
  Coins,
  Bitcoin,
  ShieldAlert,
  FileDown,
  Gauge,
} from "lucide-react";
import { ToastContainer } from "react-toastify";
import "react-toastify/dist/ReactToastify.css";
import "./App.css";
import BrandMark from "./components/BrandMark";

import DashboardPage from "./pages/DashboardPage";
import SverkaPage from "./pages/SverkaPage";
import SplitsPage from "./pages/SplitsPage";
import SettingsPage from "./pages/SettingsPage";
import LoginPage from "./pages/LoginPage";
import ProfilePage from "./pages/ProfilePage";
import PositionsPage from "./pages/PositionsPage";
import UnityExchangePage from "./pages/UnityExchangePage";
import FundingFeePage from "./pages/FundingFeePage";
import BalanceHistoryPage from "./pages/BalanceHistoryPage";
import BackLogPage from "./pages/BackLogPage";
import ConvertTemplatePage from "./pages/ConvertTemplatePage";
import InvestorReportsPage from "./pages/InvestorReportsPage";
import IncomePage from "./pages/IncomePage";
import CryptoTxPage from "./pages/CryptoTxPage";
import TradeMonitorPage from "./pages/TradeMonitorPage";
import RiskPage from "./pages/RiskPage";
import TradeExportPage from "./pages/TradeExportPage";


// Подсветка
const isActivePath = (pathname, to) => {
  if (to === "/") return pathname === "/";
  return pathname === to || pathname.startsWith(to + "/");
};

const NavButton = ({ to, icon: Icon, label }) => {
  const location = useLocation();
  const active = isActivePath(location.pathname, to);

  return (
    <Link to={to} className={`nav-btn ${active ? "active" : ""}`} aria-current={active ? "page" : undefined}>
      <Icon size={18} style={{ marginRight: "11px" }} />
      {label}
    </Link>
  );
};

const NavGroup = ({ label, children }) => (
  <div className="nav-group" role="group" aria-label={label}>
    <div className="nav-group__label" aria-hidden="true">{label}</div>
    {children}
  </div>
);

const ProtectedRoute = ({ isAuthenticated }) => {
  const location = useLocation();

  if (!isAuthenticated) {
    const next = location.pathname + location.search + location.hash;
    return <Navigate to={`/login?next=${encodeURIComponent(next)}`} replace />;
  }

  return <Outlet />;
};


const AppLayout = ({ isAdmin, canIncome }) => {
  return (
    <div className="app-container">
      <aside className="sidebar">
        <div className="logo-area">
          <BrandMark size={30} />
          <div>
            <h2>NeoCore</h2>
            <span className="logo-sub">Back Office Platform</span>
          </div>
        </div>

        <nav className="nav-menu" aria-label="Разделы">
          <NavButton to="/" icon={LayoutDashboard} label="Главная" />
          <NavButton to="/investor-reports" icon={FileText} label="Отчёты инвесторов" />

          <NavGroup label="Сверки">
            <NavButton to="/sverka" icon={FileDiff} label="Сверка" />
            <NavButton to="/unity-exchange" icon={FileDiff} label="Unity ↔ Биржа" />
            <NavButton to="/positions" icon={Scale} label="Сверка позиций" />
            <NavButton to="/splits" icon={Layers} label="Сплиты" />
          </NavGroup>
          <NavGroup label="Контроль">
            <NavButton to="/trade-monitor" icon={ShieldAlert} label="Бот мониторинга сделок" />
            <NavButton to="/risk" icon={Gauge} label="Риск и маржа" />
          </NavGroup>
          <NavGroup label="Отчёты">
            <NavButton to="/trade-export" icon={FileDown} label="Выгрузка сделок" />
            <NavButton to="/balances" icon={BarChart3} label="Остатки" />
            {canIncome && <NavButton to="/income" icon={Coins} label="Доходы" />}
            <NavButton to="/convert-template" icon={ArrowRightLeft} label="Конверт Шаблон" />
          </NavGroup>
          <NavGroup label="Операции">
            <NavButton to="/funding-fee" icon={TrendingUp} label="Funding Fee" />
            <NavButton to="/crypto-tx" icon={Bitcoin} label="Крипто-транзакции" />
          </NavGroup>
          {isAdmin && (
            <NavGroup label="Админ">
              <NavButton to="/backlog" icon={ClipboardList} label="BackLog" />
            </NavGroup>
          )}
        </nav>
        <nav className="nav-footer" aria-label="Профиль и настройки">
          <NavButton to="/profile" icon={User} label="Профиль" />
          <NavButton to="/settings" icon={Settings} label="Настройки" />
        </nav>
      </aside>

      <main className="content-area">
        <div className="content-inner">
          <Outlet />
        </div>
      </main>

      <ToastContainer position="bottom-right" theme="light" />
    </div>
  );
};

const LoginRoute = ({ isAuthenticated, onLogin }) => {
  const navigate = useNavigate();
  const [params] = useSearchParams();

  useEffect(() => {
    if (isAuthenticated) navigate("/", { replace: true });
  }, [isAuthenticated, navigate]);

  const handleLogin = () => {
    onLogin?.();

    const nextRaw = params.get("next");
    const next = nextRaw ? decodeURIComponent(nextRaw) : "/";

    // блокируем редиректы на API/служебные маршруты
    const blockedPrefixes = ["/token", "/api", "/health", "/docs", "/openapi"];
    const safeNext = blockedPrefixes.some((p) => next === p || next.startsWith(p + "/"))
      ? "/"
      : next;

    navigate(safeNext, { replace: true });
  };

  return <LoginPage onLogin={handleLogin} />;
};

function App() {
  const [isLoading, setIsLoading]         = useState(true);
  const [isAuthenticated, setIsAuthenticated] = useState(false);
  const [isAdmin, setIsAdmin]             = useState(false);
  const [userDept, setUserDept]           = useState("");
  const [canIncome, setCanIncome]         = useState(false);

  const checkAuth = () =>
    axios.get("/api/v1/profile", { withCredentials: true })
      .then(({ data }) => {
        setIsAuthenticated(true);
        setIsAdmin(data?.is_admin === true);
        setUserDept(data?.department || "");
        setCanIncome(data?.can_income === true);
      })
      .catch(() => {
        setIsAuthenticated(false);
        setIsAdmin(false);
        setUserDept("");
        setCanIncome(false);
      });

  useEffect(() => {
    checkAuth().finally(() => setIsLoading(false));
  }, []);

  const handleLogout = () => {
    axios.post("/api/v1/logout", {}, { withCredentials: true })
      .finally(() => {
        setIsAuthenticated(false);
        setIsAdmin(false);
        setUserDept("");
        setCanIncome(false);
      });
  };

  const handleLoginState = () => {
    checkAuth();
  };

  if (isLoading) return <div>Загрузка...</div>;

  return (
    <Router>
      <Routes>
        {/* public */}
        <Route path="/login" element={<LoginRoute isAuthenticated={isAuthenticated} onLogin={handleLoginState} />} />

        {/* protected */}
        <Route element={<ProtectedRoute isAuthenticated={isAuthenticated} />}>
          <Route element={<AppLayout isAdmin={isAdmin} canIncome={canIncome} userDept={userDept} />}>
            <Route path="/" element={<DashboardPage />} />
            <Route path="/sverka" element={<SverkaPage />} />
            <Route path="/splits" element={<SplitsPage />} />
            <Route path="/unity-exchange" element={<UnityExchangePage />} />
            <Route path="/positions" element={<PositionsPage />} />
            <Route path="/funding-fee" element={<FundingFeePage />} />
            <Route path="/balances" element={<BalanceHistoryPage />} />
            <Route path="/convert-template" element={<ConvertTemplatePage />} />
            <Route path="/investor-reports" element={<InvestorReportsPage />} />
            {canIncome && <Route path="/income" element={<IncomePage />} />}
            <Route path="/crypto-tx" element={<CryptoTxPage />} />
            <Route path="/trade-monitor" element={<TradeMonitorPage />} />
            <Route path="/risk" element={<RiskPage />} />
            <Route path="/trade-export" element={<TradeExportPage />} />
            <Route path="/profile" element={<ProfilePage onLogout={handleLogout} />} />
            <Route path="/settings" element={<SettingsPage />} />
            {isAdmin && <Route path="/backlog" element={<BackLogPage />} />}

            <Route path="*" element={<Navigate to="/" replace />} />
          </Route>
        </Route>
      </Routes>
    </Router>
  );
}

export default App;
