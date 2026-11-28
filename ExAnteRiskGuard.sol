// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/// @title ExAnteRiskGuard — Minimal On-Chain Survival Gate for Off-Chain Secret Strategies
/// @notice Reference blueprint (NOT audited for mainnet production).
///         Keeps strategy alpha 100% private off-chain while making S_price, S_struct,
///         reduce-only safety, One-Way Cold Vault sweeping, and the 48h Ulysses Timelock
///         cryptographically unbypassable on-chain.
contract ExAnteRiskGuard {
    uint256 public constant BPS = 10_000;
    uint256 public constant TIMELOCK_DELAY = 48 hours;

    address public immutable owner;       // Cold multi-sig (controls config & vault sweeps)
    address public immutable coldVault;   // Immutable one-way destination for swept profits
    address public operator;              // Off-chain strategy bot (can NEVER withdraw funds)

    // Core survival invariants (all integer math — zero floating point)
    uint256 public minSPrice;             // e.g. 10 (meaning 10x sigma to Floor)
    uint256 public maxStructBps;          // e.g. 3000 (30% max exposure per single asset/venue)
    uint256 public volFloorBps;           // e.g. 300 (3% minimum daily vol assumption)
    uint256 public maxOracleAge;          // Dead-Man's Lease in seconds (e.g. 300s)
    uint256 public survivalFloor;         // Absolute equity floor in quote units (e.g. USDC 6 dec)

    // Pending Ulysses Timelock config (only used when loosening limits)
    bool public hasPendingConfig;
    uint256 public pendingMinSPrice;
    uint256 public pendingMaxStructBps;
    uint256 public pendingVolFloorBps;
    uint256 public pendingActivatesAt;

    // Bookkept exposures (in production, reconcile against actual vault/protocol positions)
    mapping(address => bool) public approvedVenue;
    mapping(address => uint256) public venueExposure;
    mapping(bytes32 => uint256) public assetExposure;
    uint256 public totalLongDollarVol;    // Sum(notional * sigmaBps) / BPS
    uint256 public totalShortDollarVol;   // Sum(notional * sigmaBps) / BPS

    event TradeApproved(address indexed venue, bytes32 indexed asset, bool isLong, uint256 notional, bool reduceOnly);
    event ConfigTightened(uint256 minSPrice, uint256 maxStructBps, uint256 volFloorBps);
    event ConfigLoosenQueued(uint256 minSPrice, uint256 maxStructBps, uint256 volFloorBps, uint256 activatesAt);
    event ConfigLoosened(uint256 minSPrice, uint256 maxStructBps, uint256 volFloorBps);
    event VaultSwept(address indexed coldVault, uint256 amount, uint256 newFloor);
    event OperatorUpdated(address indexed previousOperator, address indexed newOperator);

    error Unauthorized();
    error InvalidInput();
    error UnapprovedVenue();
    error StaleOracle();
    error StructuralBulkheadBreached();
    error PriceSurvivalBreached();
    error TimelockNotReady();
    error InvalidConfig();

    modifier onlyOwner() {
        if (msg.sender != owner) revert Unauthorized();
        _;
    }

    modifier onlyOperator() {
        if (msg.sender != operator) revert Unauthorized();
        _;
    }

    constructor(
        address _coldVault,
        address _operator,
        uint256 _initialFloor,
        uint256 _minSPrice,
        uint256 _maxStructBps,
        uint256 _volFloorBps,
        uint256 _maxOracleAge
    ) {
        if (
            _coldVault == address(0)
                || _operator == address(0)
                || _minSPrice == 0
                || _maxStructBps == 0
                || _maxStructBps > BPS
                || _volFloorBps == 0
                || _maxOracleAge == 0
        ) revert InvalidConfig();
        owner = msg.sender;
        coldVault = _coldVault;
        operator = _operator;
        survivalFloor = _initialFloor;
        minSPrice = _minSPrice;
        maxStructBps = _maxStructBps;
        volFloorBps = _volFloorBps;
        maxOracleAge = _maxOracleAge;
    }

    function setVenueApproval(address venue, bool allowed) external onlyOwner {
        approvedVenue[venue] = allowed;
    }

    /// @notice Rotate the off-chain operator. The operator can never withdraw funds.
    function setOperator(address newOperator) external onlyOwner {
        if (newOperator == address(0)) revert InvalidInput();
        emit OperatorUpdated(operator, newOperator);
        operator = newOperator;
    }

    /// @notice Asymmetric Ulysses Timelock: tightening applies in 0s; loosening waits 48h.
    function requestConfigUpdate(
        uint256 newMinSPrice,
        uint256 newMaxStructBps,
        uint256 newVolFloorBps
    ) external onlyOwner {
        if (
            newMinSPrice == 0
                || newMaxStructBps == 0
                || newMaxStructBps > BPS
                || newVolFloorBps == 0
        ) revert InvalidConfig();
        bool isLoosening = (
            newMinSPrice < minSPrice
                || newMaxStructBps > maxStructBps
                || newVolFloorBps < volFloorBps
        );
        if (!isLoosening) {
            minSPrice = newMinSPrice;
            maxStructBps = newMaxStructBps;
            volFloorBps = newVolFloorBps;
            hasPendingConfig = false;
            emit ConfigTightened(minSPrice, maxStructBps, volFloorBps);
        } else {
            pendingMinSPrice = newMinSPrice;
            pendingMaxStructBps = newMaxStructBps;
            pendingVolFloorBps = newVolFloorBps;
            pendingActivatesAt = block.timestamp + TIMELOCK_DELAY;
            hasPendingConfig = true;
            emit ConfigLoosenQueued(newMinSPrice, newMaxStructBps, newVolFloorBps, pendingActivatesAt);
        }
    }

    function activatePendingConfig() external onlyOwner {
        if (!hasPendingConfig || block.timestamp < pendingActivatesAt) revert TimelockNotReady();
        minSPrice = pendingMinSPrice;
        maxStructBps = pendingMaxStructBps;
        volFloorBps = pendingVolFloorBps;
        hasPendingConfig = false;
        emit ConfigLoosened(minSPrice, maxStructBps, volFloorBps);
    }

    /// @notice Ex-Ante Survival Gate called by off-chain bot before routing a trade.
    ///         In a full Vault/Safe Guard, `totalEquity`, `sigmaBps`, and `oracleTs` are read directly
    ///         from tamper-resistant on-chain oracles (Chainlink/Pyth + TWAP) and post-tx balance delta is verified.
    /// @dev Blueprint limitation: aggregate dollar-vol is bookkept, not per-position entry sigma.
    ///      An entry adds `notional * entrySigma / BPS`, while a reduceOnly call subtracts
    ///      `notional * currentSigma / BPS`. If volatility changes between entry and exit, the
    ///      aggregate can remain inflated or be zeroed prematurely. A production guard needs a
    ///      position registry keyed by venue/asset (or signed exposure deltas) so reductions use
    ///      the same sigma that was added at entry.
    ///      For `reduceOnly`, `isLong` identifies the position side being reduced. This differs
    ///      from Python `RiskCore`, where `side` identifies the execution order side.
    function checkAndRecordTrade(
        address venue,
        bytes32 asset,
        bool isLong,
        uint256 notional,
        bool reduceOnly,
        uint256 totalEquity,
        uint256 oracleSigmaBps,
        uint256 oracleUpdatedAt
    ) external onlyOperator {
        if (!approvedVenue[venue]) revert UnapprovedVenue();
        // Reject zero-notional spam and future oracle timestamps, which would
        // otherwise underflow `oracleUpdatedAt + maxOracleAge` and bypass the lease.
        if (notional == 0 || oracleUpdatedAt > block.timestamp) revert InvalidInput();

        uint256 effSigma = oracleSigmaBps > volFloorBps ? oracleSigmaBps : volFloorBps;
        uint256 dVol = (notional * effSigma) / BPS;

        // Rule 0: Always allow reducing existing exposure (never trap inside a burning building!)
        if (reduceOnly) {
            venueExposure[venue] = venueExposure[venue] > notional ? venueExposure[venue] - notional : 0;
            assetExposure[asset] = assetExposure[asset] > notional ? assetExposure[asset] - notional : 0;
            // dVol uses the current oracleSigmaBps, not the entry sigma. See the NatSpec above.
            if (isLong) {
                totalLongDollarVol = totalLongDollarVol > dVol ? totalLongDollarVol - dVol : 0;
            } else {
                totalShortDollarVol = totalShortDollarVol > dVol ? totalShortDollarVol - dVol : 0;
            }
            emit TradeApproved(venue, asset, isLong, notional, true);
            return;
        }

        // 1. Dead-Man's Oracle Freshness Lease
        if (block.timestamp > oracleUpdatedAt + maxOracleAge) revert StaleOracle();

        // 2. Structural Bulkhead Check (S_struct <= maxStructBps)
        uint256 maxAllowedDomain = (totalEquity * maxStructBps) / BPS;
        uint256 nextVenueExp = venueExposure[venue] + notional;
        uint256 nextAssetExp = assetExposure[asset] + notional;
        if (nextVenueExp > maxAllowedDomain || nextAssetExp > maxAllowedDomain) {
            revert StructuralBulkheadBreached();
        }

        // 3. Price Survival Check (S_price >= minSPrice against survivalFloor)
        if (totalEquity <= survivalFloor) revert PriceSurvivalBreached();
        uint256 cushion = totalEquity - survivalFloor;

        uint256 nextLong = isLong ? totalLongDollarVol + dVol : totalLongDollarVol;
        uint256 nextShort = isLong ? totalShortDollarVol : totalShortDollarVol + dVol;
        uint256 bigSide = nextLong >= nextShort ? nextLong : nextShort;
        uint256 smallSide = nextLong >= nextShort ? nextShort : nextLong;
        // Worst-case same-side stacking + 25% residual risk on opposite-side hedge
        uint256 portfolioDollarVol = bigSide + (smallSide / 4);

        if (portfolioDollarVol * minSPrice > cushion) revert PriceSurvivalBreached();

        // Commit state
        venueExposure[venue] = nextVenueExp;
        assetExposure[asset] = nextAssetExp;
        totalLongDollarVol = nextLong;
        totalShortDollarVol = nextShort;

        emit TradeApproved(venue, asset, isLong, notional, false);
    }

    /// @notice Record a one-way profit sweep to immutable coldVault and rescale survivalFloor proportionally.
    function recordVaultSweep(uint256 equityBefore, uint256 sweepAmount) external onlyOwner {
        require(sweepAmount > 0 && sweepAmount < equityBefore, "INVALID_SWEEP");
        uint256 equityAfter = equityBefore - sweepAmount;
        survivalFloor = (survivalFloor * equityAfter) / equityBefore;
        emit VaultSwept(coldVault, sweepAmount, survivalFloor);
    }
}
