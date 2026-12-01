// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/// @title ExAnteRiskGuard — Minimal On-Chain Survival Gate for Off-Chain Secret Strategies
/// @notice Reference blueprint (NOT audited for mainnet production).
///         Checks operator-supplied inputs and records modeled exposure without
///         executing trades, verifying venue positions, or transferring custody.
///         Public calls and events expose the submitted trade parameters.
contract ExAnteRiskGuard {
    uint256 public constant BPS = 10_000;
    uint256 public constant TIMELOCK_DELAY = 48 hours;
    uint256 public constant MAX_ACTIVE_ASSETS = 32;
    uint256 public constant MAX_ACTIVE_VENUES = 32;

    address public owner;                 // Cold multi-sig (controls config & vault sweeps)
    address public pendingOwner;
    address public immutable coldVault;   // Immutable one-way destination for swept profits
    address public operator;              // Off-chain strategy bot (can NEVER withdraw funds)

    // Core survival invariants (all integer math — zero floating point)
    uint256 public minSPrice;             // e.g. 10 (meaning 10x sigma to Floor)
    uint256 public maxStructBps;          // e.g. 3000 (30% max exposure per single asset/venue)
    uint256 public volFloorBps;           // e.g. 300 (3% minimum daily vol assumption)
    uint256 public maxOracleAge;          // Dead-Man's Lease in seconds (e.g. 300s)
    uint256 public survivalFloor;         // Absolute equity floor in quote units (e.g. USDC 6 dec)
    uint256 public hedgeAlphaBps = 2_500; // Residual risk weight on opposite-side hedges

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
    struct PositionExposure {
        uint256 notional;
        bytes32 asset;
    }
    mapping(bytes32 => PositionExposure) private positions;
    mapping(bytes32 => uint256) public assetLongNotional;
    mapping(bytes32 => uint256) public assetShortNotional;
    mapping(bytes32 => uint256) public assetSigmaBps;
    mapping(bytes32 => uint256) public assetOracleUpdatedAt;
    bytes32[] public activeAssets;
    address[] public activeVenues;
    mapping(bytes32 => uint256) private assetIndex;
    mapping(address => uint256) private venueIndex;

    bool public hasPendingVaultSweep;
    uint256 public pendingVaultFloor;
    uint256 public pendingVaultBaseFloor;
    uint256 public pendingVaultSweepAmount;
    uint256 public vaultSweepActivatesAt;

    bool public hasPendingHedgeAlpha;
    uint256 public pendingHedgeAlphaBps;
    uint256 public hedgeAlphaActivatesAt;

    bool public hasPendingMaxOracleAge;
    uint256 public pendingMaxOracleAge;
    uint256 public maxOracleAgeActivatesAt;

    event TradeApproved(address indexed venue, bytes32 indexed asset, bool isLong, uint256 notional, bool reduceOnly);
    event ConfigTightened(uint256 minSPrice, uint256 maxStructBps, uint256 volFloorBps);
    event ConfigLoosenQueued(uint256 minSPrice, uint256 maxStructBps, uint256 volFloorBps, uint256 activatesAt);
    event ConfigLoosened(uint256 minSPrice, uint256 maxStructBps, uint256 volFloorBps);
    event VaultSweepQueued(uint256 sweepAmount, uint256 newFloor, uint256 activatesAt);
    event VaultSwept(address indexed coldVault, uint256 amount, uint256 newFloor);
    event VaultSweepCancelled();
    event SurvivalFloorRaised(uint256 previousFloor, uint256 newFloor);
    event VenueApprovalUpdated(address indexed venue, bool allowed);
    event OperatorUpdated(address indexed previousOperator, address indexed newOperator);
    event OwnershipTransferStarted(address indexed previousOwner, address indexed pendingOwner);
    event OwnershipTransferred(address indexed previousOwner, address indexed newOwner);
    event HedgeAlphaUpdated(uint256 hedgeAlphaBps);
    event HedgeAlphaQueued(uint256 hedgeAlphaBps, uint256 activatesAt);
    event MaxOracleAgeUpdated(uint256 maxOracleAge);
    event MaxOracleAgeQueued(uint256 maxOracleAge, uint256 activatesAt);
    event VolatilityMarkUpdated(bytes32 indexed asset, uint256 sigmaBps, uint256 updatedAt);

    error Unauthorized();
    error InvalidInput();
    error UnapprovedVenue();
    error StaleOracle();
    error StructuralBulkheadBreached();
    error PriceSurvivalBreached();
    error TimelockNotReady();
    error InvalidConfig();
    error StaleVaultSweep();
    error ExposureLimitExceeded();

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
                || _initialFloor == 0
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
        if (venue == address(0)) revert InvalidInput();
        approvedVenue[venue] = allowed;
        emit VenueApprovalUpdated(venue, allowed);
    }

    function transferOwnership(address newOwner) external onlyOwner {
        if (newOwner == address(0)) revert InvalidInput();
        pendingOwner = newOwner;
        emit OwnershipTransferStarted(owner, newOwner);
    }

    function acceptOwnership() external {
        if (msg.sender != pendingOwner) revert Unauthorized();
        address previous = owner;
        owner = msg.sender;
        pendingOwner = address(0);
        emit OwnershipTransferred(previous, owner);
    }

    function raiseSurvivalFloor(uint256 newFloor) external onlyOwner {
        if (newFloor == 0 || newFloor < survivalFloor) revert InvalidInput();
        uint256 previous = survivalFloor;
        survivalFloor = newFloor;
        emit SurvivalFloorRaised(previous, newFloor);
    }

    /// @notice Rotate the off-chain operator. The operator can never withdraw funds.
    function setOperator(address newOperator) external onlyOwner {
        if (newOperator == address(0)) revert InvalidInput();
        emit OperatorUpdated(operator, newOperator);
        operator = newOperator;
    }

    function positionKey(address venue, bytes32 asset, bool isLong) public pure returns (bytes32) {
        return keccak256(abi.encode(venue, asset, isLong));
    }

    /// @notice Record an operator-supplied volatility mark for one asset.
    /// @dev These marks are not authenticated oracle values; production integration
    ///      must independently verify their source and reconcile actual positions.
    function updateVolatilityMark(bytes32 asset, uint256 sigmaBps, uint256 updatedAt) external onlyOperator {
        _updateVolatilityMark(asset, sigmaBps, updatedAt);
    }

    function _updateVolatilityMark(bytes32 asset, uint256 sigmaBps, uint256 updatedAt) internal {
        if (asset == bytes32(0) || updatedAt > block.timestamp || updatedAt < assetOracleUpdatedAt[asset]) {
            revert InvalidInput();
        }
        if (block.timestamp - updatedAt > maxOracleAge) revert StaleOracle();
        if (updatedAt == assetOracleUpdatedAt[asset] && sigmaBps < assetSigmaBps[asset]) {
            sigmaBps = assetSigmaBps[asset];
        }
        assetSigmaBps[asset] = sigmaBps;
        assetOracleUpdatedAt[asset] = updatedAt;
        emit VolatilityMarkUpdated(asset, sigmaBps, updatedAt);
    }

    function _dollarVol(uint256 notional, uint256 sigmaBps) internal pure returns (uint256) {
        uint256 product = notional * sigmaBps;
        return product / BPS + (product % BPS == 0 ? 0 : 1);
    }

    function _effectiveSigma(bytes32 asset) internal view returns (uint256) {
        uint256 sigma = assetSigmaBps[asset];
        return sigma > volFloorBps ? sigma : volFloorBps;
    }

    function _totalDollarVol(bool isLong, bool requireFresh) internal view returns (uint256 total) {
        for (uint256 index; index < activeAssets.length; ++index) {
            bytes32 asset = activeAssets[index];
            if (requireFresh && (assetOracleUpdatedAt[asset] > block.timestamp
                || block.timestamp - assetOracleUpdatedAt[asset] > maxOracleAge)) revert StaleOracle();
            uint256 notional = isLong ? assetLongNotional[asset] : assetShortNotional[asset];
            total += _dollarVol(notional, _effectiveSigma(asset));
        }
    }

    function totalLongDollarVol() external view returns (uint256) {
        return _totalDollarVol(true, false);
    }

    function totalShortDollarVol() external view returns (uint256) {
        return _totalDollarVol(false, false);
    }

    function positionExposure(bytes32 key) external view returns (uint256 notional, uint256 dollarVol) {
        PositionExposure storage position = positions[key];
        notional = position.notional;
        if (notional != 0) dollarVol = _dollarVol(notional, _effectiveSigma(position.asset));
    }

    function _removeAsset(bytes32 asset) internal {
        uint256 index = assetIndex[asset] - 1;
        bytes32 last = activeAssets[activeAssets.length - 1];
        activeAssets[index] = last;
        assetIndex[last] = index + 1;
        activeAssets.pop();
        delete assetIndex[asset];
    }

    function _removeVenue(address venue) internal {
        uint256 index = venueIndex[venue] - 1;
        address last = activeVenues[activeVenues.length - 1];
        activeVenues[index] = last;
        venueIndex[last] = index + 1;
        activeVenues.pop();
        delete venueIndex[venue];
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

    function requestHedgeAlphaUpdate(uint256 newHedgeAlphaBps) external onlyOwner {
        if (newHedgeAlphaBps > BPS) revert InvalidConfig();
        if (newHedgeAlphaBps < hedgeAlphaBps) {
            pendingHedgeAlphaBps = newHedgeAlphaBps;
            hedgeAlphaActivatesAt = block.timestamp + TIMELOCK_DELAY;
            hasPendingHedgeAlpha = true;
            emit HedgeAlphaQueued(newHedgeAlphaBps, hedgeAlphaActivatesAt);
        } else {
            hedgeAlphaBps = newHedgeAlphaBps;
            hasPendingHedgeAlpha = false;
            emit HedgeAlphaUpdated(newHedgeAlphaBps);
        }
    }

    function activatePendingHedgeAlpha() external onlyOwner {
        if (!hasPendingHedgeAlpha || block.timestamp < hedgeAlphaActivatesAt) {
            revert TimelockNotReady();
        }
        hedgeAlphaBps = pendingHedgeAlphaBps;
        hasPendingHedgeAlpha = false;
        emit HedgeAlphaUpdated(hedgeAlphaBps);
    }

    function requestMaxOracleAgeUpdate(uint256 newMaxOracleAge) external onlyOwner {
        if (newMaxOracleAge == 0) revert InvalidConfig();
        if (newMaxOracleAge > maxOracleAge) {
            pendingMaxOracleAge = newMaxOracleAge;
            maxOracleAgeActivatesAt = block.timestamp + TIMELOCK_DELAY;
            hasPendingMaxOracleAge = true;
            emit MaxOracleAgeQueued(newMaxOracleAge, maxOracleAgeActivatesAt);
        } else {
            maxOracleAge = newMaxOracleAge;
            hasPendingMaxOracleAge = false;
            emit MaxOracleAgeUpdated(newMaxOracleAge);
        }
    }

    function activatePendingMaxOracleAge() external onlyOwner {
        if (!hasPendingMaxOracleAge || block.timestamp < maxOracleAgeActivatesAt) {
            revert TimelockNotReady();
        }
        maxOracleAge = pendingMaxOracleAge;
        hasPendingMaxOracleAge = false;
        emit MaxOracleAgeUpdated(maxOracleAge);
    }

    /// @notice Ex-Ante Survival Gate called by off-chain bot before routing a trade.
    ///         In a full Vault/Safe Guard, `totalEquity`, `sigmaBps`, and `oracleTs` are read directly
    ///         from tamper-resistant on-chain oracles (Chainlink/Pyth + TWAP) and post-tx balance delta is verified.
    /// @dev Blueprint limitation: `totalEquity`, `oracleSigmaBps`, and `oracleUpdatedAt`
    ///      are operator-supplied, and the contract does not verify that a token transfer
    ///      actually occurred. Every opening reprices all active assets using their
    ///      latest fresh operator-supplied marks and the current volatility floor.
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
        if (notional == 0 || asset == bytes32(0) || venue == address(0)) revert InvalidInput();
        bytes32 key = positionKey(venue, asset, isLong);

        // Rule 0: Always allow reducing existing exposure (never trap inside a burning building!)
        if (reduceOnly) {
            PositionExposure memory entry = positions[key];
            if (entry.notional == 0) revert InvalidInput();
            if (notional > entry.notional) revert InvalidInput();
            if (notional == entry.notional) {
                delete positions[key];
            } else {
                positions[key].notional = entry.notional - notional;
            }
            venueExposure[venue] -= notional;
            assetExposure[asset] -= notional;
            if (isLong) {
                assetLongNotional[asset] -= notional;
            } else {
                assetShortNotional[asset] -= notional;
            }
            if (venueExposure[venue] == 0) _removeVenue(venue);
            if (assetExposure[asset] == 0) _removeAsset(asset);
            emit TradeApproved(venue, asset, isLong, notional, true);
            return;
        }

        if (!approvedVenue[venue]) revert UnapprovedVenue();
        _updateVolatilityMark(asset, oracleSigmaBps, oracleUpdatedAt);
        if (assetExposure[asset] == 0) {
            if (activeAssets.length >= MAX_ACTIVE_ASSETS) revert ExposureLimitExceeded();
            activeAssets.push(asset);
            assetIndex[asset] = activeAssets.length;
        }
        if (venueExposure[venue] == 0) {
            if (activeVenues.length >= MAX_ACTIVE_VENUES) revert ExposureLimitExceeded();
            activeVenues.push(venue);
            venueIndex[venue] = activeVenues.length;
        }
        venueExposure[venue] += notional;
        assetExposure[asset] += notional;
        if (isLong) assetLongNotional[asset] += notional;
        else assetShortNotional[asset] += notional;
        PositionExposure storage position = positions[key];
        position.asset = asset;
        position.notional += notional;

        // 2. Structural Bulkhead Check (S_struct <= maxStructBps)
        uint256 maxAllowedDomain = (totalEquity * maxStructBps) / BPS;
        for (uint256 index; index < activeVenues.length; ++index) {
            if (venueExposure[activeVenues[index]] > maxAllowedDomain) revert StructuralBulkheadBreached();
        }
        for (uint256 index; index < activeAssets.length; ++index) {
            if (assetExposure[activeAssets[index]] > maxAllowedDomain) revert StructuralBulkheadBreached();
        }

        // 3. Price Survival Check (S_price >= minSPrice against survivalFloor)
        if (totalEquity <= survivalFloor) revert PriceSurvivalBreached();
        uint256 cushion = totalEquity - survivalFloor;

        uint256 nextLong = _totalDollarVol(true, true);
        uint256 nextShort = _totalDollarVol(false, true);
        uint256 bigSide = nextLong >= nextShort ? nextLong : nextShort;
        uint256 smallSide = nextLong >= nextShort ? nextShort : nextLong;
        // Worst-case same-side stacking + configured residual risk on the hedge.
        uint256 portfolioDollarVol = bigSide
            + ((smallSide * hedgeAlphaBps + BPS - 1) / BPS);

        if (portfolioDollarVol * minSPrice > cushion) revert PriceSurvivalBreached();

        emit TradeApproved(venue, asset, isLong, notional, false);
    }

    /// @notice Queue a one-way profit sweep; the floor reduction waits for the Ulysses timelock.
    function requestVaultSweep(uint256 equityBefore, uint256 sweepAmount) external onlyOwner {
        if (equityBefore < survivalFloor) revert InvalidInput();
        require(sweepAmount > 0 && sweepAmount < equityBefore, "INVALID_SWEEP");
        uint256 equityAfter = equityBefore - sweepAmount;
        uint256 floorProduct = survivalFloor * equityAfter;
        uint256 newFloor = floorProduct / equityBefore + (floorProduct % equityBefore == 0 ? 0 : 1);
        if (newFloor == 0) revert InvalidInput();
        pendingVaultFloor = newFloor;
        pendingVaultBaseFloor = survivalFloor;
        pendingVaultSweepAmount = sweepAmount;
        vaultSweepActivatesAt = block.timestamp + TIMELOCK_DELAY;
        hasPendingVaultSweep = true;
        emit VaultSweepQueued(sweepAmount, newFloor, vaultSweepActivatesAt);
    }

    function cancelVaultSweep() external onlyOwner {
        if (!hasPendingVaultSweep) revert InvalidInput();
        hasPendingVaultSweep = false;
        pendingVaultFloor = 0;
        pendingVaultBaseFloor = 0;
        pendingVaultSweepAmount = 0;
        vaultSweepActivatesAt = 0;
        emit VaultSweepCancelled();
    }

    function executeVaultSweep() external onlyOwner {
        if (!hasPendingVaultSweep || block.timestamp < vaultSweepActivatesAt) {
            revert TimelockNotReady();
        }
        if (survivalFloor != pendingVaultBaseFloor) revert StaleVaultSweep();
        survivalFloor = pendingVaultFloor;
        hasPendingVaultSweep = false;
        uint256 sweptAmount = pendingVaultSweepAmount;
        pendingVaultFloor = 0;
        pendingVaultBaseFloor = 0;
        pendingVaultSweepAmount = 0;
        vaultSweepActivatesAt = 0;
        emit VaultSwept(coldVault, sweptAmount, survivalFloor);
    }
}
