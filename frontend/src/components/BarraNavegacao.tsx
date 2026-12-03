import {
  AlertTriangle,
  CloudSun,
  Database,
  LayoutDashboard,
  Map as MapIcon,
  Menu,
  X,
} from "lucide-react";
import type { SecaoNav } from "../tipos";

interface BarraNavegacaoProps {
  secaoAtiva: SecaoNav;
  menuAberto: boolean;
  online: boolean;
  totalAlertas: number;
  onNavegar: (secao: SecaoNav) => void;
  onAlternarMenu: () => void;
  onFecharMenu: () => void;
}

interface ItemNav {
  id: SecaoNav;
  rotulo: string;
  icone: typeof LayoutDashboard;
}

const ITENS_NAV: readonly ItemNav[] = [
  { id: "visao-geral", rotulo: "Visão geral", icone: LayoutDashboard },
  { id: "mapa", rotulo: "Mapa", icone: MapIcon },
  { id: "alertas", rotulo: "Alertas", icone: AlertTriangle },
  { id: "fontes", rotulo: "Fontes de dados", icone: Database },
];

export function BarraNavegacao({
  secaoAtiva,
  menuAberto,
  online,
  totalAlertas,
  onNavegar,
  onAlternarMenu,
  onFecharMenu,
}: BarraNavegacaoProps) {
  return (
    <>
      {/* Barra lateral translúcida (vidro líquido discreto) no desktop */}
      <aside className="sidebar-rail" aria-label="Navegação principal">
        <div className="sidebar-sticky-inner">
          <div className="sidebar-brand">
            <span className="sidebar-brand-icon" aria-hidden="true">
              <CloudSun size={18} strokeWidth={1.9} />
            </span>
            <div className="sidebar-brand-text">
              <span className="sidebar-brand-title">Controle Climático</span>
              <span className="sidebar-brand-sub">Brasil</span>
            </div>
          </div>

          <div className="sidebar-section-label">Seções</div>

          <nav className="rail-nav">
            {ITENS_NAV.map((item) => {
              const Icone = item.icone;
              const ativo = secaoAtiva === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  className={`rail-item${ativo ? " active" : ""}`}
                  aria-current={ativo ? "location" : undefined}
                  onClick={() => onNavegar(item.id)}
                >
                  <Icone size={17} strokeWidth={1.8} className="rail-item-icon" aria-hidden="true" />
                  <span className="rail-item-label">{item.rotulo}</span>
                  {item.id === "alertas" && totalAlertas > 0 && (
                    <span className="rail-badge" aria-hidden="true">
                      {totalAlertas > 99 ? "99+" : totalAlertas}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>

          <div className="rail-footer">
            <span
              className={`rail-status-pill${online ? " online" : " offline"}`}
              title={online ? "Servidor online" : "Servidor offline"}
            >
              <i className="rail-status-dot" aria-hidden="true" />
              <span>{online ? "Online" : "Offline"}</span>
            </span>
            <span className="rail-monogram">BR</span>
          </div>
        </div>
      </aside>

      {/* Barra superior no celular */}
      <header className="mobile-topbar">
        <div className="mobile-brand">
          <span className="mobile-brand-icon" aria-hidden="true">
            <CloudSun size={18} strokeWidth={2} />
          </span>
          <span className="mobile-brand-title">Controle Climático</span>
        </div>

        <button
          type="button"
          className="mobile-menu-btn"
          aria-label={menuAberto ? "Fechar menu" : "Abrir menu"}
          aria-expanded={menuAberto}
          onClick={onAlternarMenu}
        >
          {menuAberto ? <X size={20} /> : <Menu size={20} />}
        </button>
      </header>

      {/* Drawer lateral no celular */}
      {menuAberto && (
        <div
          className="mobile-drawer-overlay"
          onClick={(e) => {
            if (e.target === e.currentTarget) {
              onFecharMenu();
            }
          }}
        >
          <aside className="mobile-drawer" aria-label="Menu de navegação">
            <div className="mobile-drawer-head">
              <div className="mobile-drawer-brand">
                <CloudSun size={20} strokeWidth={2} />
                <span>Controle Climático Brasil</span>
              </div>
              <button
                type="button"
                className="mobile-drawer-close"
                aria-label="Fechar menu"
                onClick={onFecharMenu}
              >
                <X size={18} />
              </button>
            </div>

            <nav className="mobile-drawer-nav">
              {ITENS_NAV.map((item) => {
                const Icone = item.icone;
                const ativo = secaoAtiva === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    className={`mobile-nav-item${ativo ? " active" : ""}`}
                    aria-current={ativo ? "location" : undefined}
                    onClick={() => {
                      onNavegar(item.id);
                      onFecharMenu();
                    }}
                  >
                    <Icone size={18} strokeWidth={1.8} />
                    <span>{item.rotulo}</span>
                    {item.id === "alertas" && totalAlertas > 0 && (
                      <span className="mobile-nav-count">{totalAlertas}</span>
                    )}
                  </button>
                );
              })}
            </nav>

            <div className="mobile-drawer-foot">
              <span className={`drawer-status${online ? " online" : " offline"}`}>
                <i className="drawer-status-dot" />
                {online ? "Servidor online" : "Servidor offline"}
              </span>
            </div>
          </aside>
        </div>
      )}
    </>
  );
}
